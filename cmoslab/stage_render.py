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
from .schematic import Drawing, Device, Pin, STEP, label_extent, placement, route, validate as validate_wires, _components, _search

RAIL = {"power", "ground"}


def validate(stage_spec):
    ds, ports = validate_spec(stage_spec)
    def exact_text(s):
        return isinstance(s,str) and bool(s) and s==s.strip() and all(ord(c)>=32 and ord(c)!=127 for c in s)
    for raw in stage_spec["devices"]:
        if not exact_text(raw.get("name")) or not all(exact_text(k) and exact_text(v) for k,v in raw["pins"].items()):
            raise ValueError("Invalid exact instance, role or net name")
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
        if not isinstance(b,dict) or not exact_text(b.get("id")):
            raise ValueError("stage requires a nonempty string id")
        for field in ("devices","inputs","outputs"):
            value=b.get(field,[])
            if not isinstance(value,list) or not all(exact_text(x) for x in value):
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
            if cls=="sym-t":s=getattr(self,"display_names",{}).get(s,s)
            super().text(x, y, s, anchor, cls, target)

    def pin(self,d,role,x,y,side):
        # Stage diagrams use the actual net name as the visible label, even
        # for node "0"; no human-readable aliases become net identities.
        p=Pin(d.name,role,d.ports[role],(x,y),side)
        self.pins.append(p)
        px,py=x*STEP,y*STEP
        if getattr(self,"conventional",False):
            # Only a selected island anchor is rendered. Reserve ordinary
            # symbol/name text now; visible pin-label geometry is audited later.
            a="end" if side=="left" else "start"
            x=px-5 if side=="left" else px+5
            y=py-5 if side in ("left","right","top") else py+4
            if side=="left" and d.source.get("_conventional_orientation",())[0:1]==("horizontal",) and d.kind in ("pmos","nmos"):
                y=py+16
            self.port_labels[p]=f'<text class="net-t" font-size="13" x="{x}" y="{y}" text-anchor="{a}">{escape(p.net)}</text>'
        elif side=="left":
            self.text(px-5,py-5,p.net,"end","net-t",p)
        else:
            self.text(px+5,py-5 if side=="right" else py+4,p.net,"start","net-t",p)
        return p

    def device(self, d, gx, gy):
        block = self.blocks[self.owner[d.name]]
        # A coupling capacitor draws left-to-right. Select orientation from
        # explicitly declared input net, not from guessed terminal names.
        orient=d.source.get("_conventional_orientation")
        if getattr(self,"conventional",False) and orient and orient[0] in ("dff","rf_port","divider_core"):
            x,y=gx*STEP,gy*STEP;kind=orient[0];roles={r.lower():r for r in d.ports}
            if kind=="dff":
                w,h=50,100
                pins=[("d",-6,-8,"left"),("ck",-6,0,"left"),("ckn",-6,8,"left"),
                      ("qbar",6,-8,"right"),("q",6,8,"right"),("vdd",0,-13,"top"),("vss",0,13,"bottom")]
            elif kind=="rf_port":
                w,h=40,40;pins=[("plus",5,0,"right"),("minus",0,6,"bottom")]
            else:
                w,h=40,40;pins=[("clk_bias" if "clk_bias" in roles else "clk",-5,0,"left"),("out",5,0,"right"),("vdd",0,-6,"top"),("vss",0,6,"bottom")]
            self.block(x-w-1,y-h-1,x+w+1,y+h+1)
            self.symbols.append(f'<g data-device="{escape(d.name,quote=True)}" data-kind="subckt">')
            self.symbols.append(f'<rect class="sym" x="{x-w}" y="{y-h}" width="{2*w}" height="{2*h}"/>')
            self.text(x,y+4,d.name,"middle")
            for rr,dx,dy,side in pins:
                px,py=x+dx*10,y+dy*10
                self.pin(d,roles[rr],gx+dx,gy+dy,side)
                if side in ("left","right"):
                    sx=x+(-w if side=="left" else w);self.line(sx,py,px,py)
                    if kind=="dff":self.text(sx+(4 if side=="left" else -4),py-5,rr.upper(),"start" if side=="left" else "end")
                else:
                    sy=y+(-h if side=="top" else h);self.line(px,sy,px,py)
            self.symbols.append("</g>")
            return
        if getattr(self,"conventional",False) and orient and orient[0]=="opamp":
            x,y=gx*STEP,gy*STEP
            roles={r.lower():r for r in d.ports};real="vinp" in roles
            pos,neg=("vinp","vinn") if real else ("vin_p","vin_n")
            vd,vs=("vdd","vss") if real else ("vspply_p","vspply_n")
            ob="vb" if real else "vref";oy=4 if real else -4
            self.block(x-51,y-101,x+51,y+101)
            self.symbols.append(f'<g data-device="{escape(d.name,quote=True)}" data-kind="subckt">')
            self.poly([(x-50,y-100),(x+50,y),(x-50,y+100),(x-50,y-100)])
            for rr,dy,symbol in ((neg,-7,"−"),(pos,7,"+")):
                self.pin(d,roles[rr],gx-6,gy+dy,"left");self.line(x-60,y+10*dy,x-50,y+10*dy)
                self.text(x-38,y+10*dy+4,symbol,"middle")
            self.pin(d,roles["vout" if "vout" in roles else "out"],gx+7,gy,"right");self.line(x+50,y,x+70,y)
            self.pin(d,roles[vd],gx,gy-13,"top");self.line(x,y-130,x,y-50)
            self.pin(d,roles[vs],gx,gy+13,"bottom");self.line(x,y+50,x,y+130)
            self.pin(d,roles[ob],gx+7,gy+oy,"right")
            self.line(x+10,y+oy*10,x+70,y+oy*10)
            self.text(x-30,y+4,d.name,"middle")
            self.symbols.append("</g>")
            return
        if getattr(self,"conventional",False) and orient and orient[0] in ("logic_tg","logic_inv"):
            x,y=gx*STEP,gy*STEP
            roles={r.lower():r for r in d.ports}
            self.block(x-41,y-31,x+41,y+31)
            self.symbols.append(f'<g data-device="{escape(d.name,quote=True)}" data-kind="subckt">')
            if orient[0]=="logic_inv":
                self.pin(d,roles["a"],gx-5,gy,"left");self.pin(d,roles["y"],gx+5,gy,"right")
                self.pin(d,roles["vdd"],gx,gy-4,"top");self.pin(d,roles["vss"],gx,gy+4,"bottom")
                self.line(x-50,y,x-22,y);self.poly([(x-22,y-21),(x+19,y),(x-22,y+21),(x-22,y-21)])
                self.circle(x+24,y,5);self.line(x+29,y,x+50,y)
                self.line(x,y-40,x,y-10);self.line(x,y+10,x,y+40)
                self.text(x-18,y-25,d.name,"end")
            else:
                a,b=("b","a") if orient[1] else ("a","b")
                self.pin(d,roles[a],gx-5,gy,"left");self.pin(d,roles[b],gx+5,gy,"right")
                self.pin(d,roles["en"],gx-2,gy-4,"top");self.pin(d,roles["enb"],gx-2,gy+4,"bottom")
                self.pin(d,roles["vdd"],gx+3,gy-4,"top");self.pin(d,roles["vss"],gx+3,gy+4,"bottom")
                self.symbols.append(f'<rect class="sym" x="{x-40}" y="{y-30}" width="80" height="60"/>')
                self.line(x-50,y,x-40,y);self.line(x+40,y,x+50,y)
                self.poly([(x-25,y-10),(x,y),(x-25,y+10),(x-25,y-10)])
                self.poly([(x+25,y-10),(x,y),(x+25,y+10),(x+25,y-10)])
                for xx in (-20,30):
                    self.line(x+xx,y-40,x+xx,y-30);self.line(x+xx,y+30,x+xx,y+40)
                self.text(x-46,y-15,d.name,"end")
            self.symbols.append("</g>")
            return
        if getattr(self,"conventional",False) and orient and orient[0]=="mirror" and d.kind in ("pmos","nmos"):
            x,y=gx*STEP,gy*STEP
            self.block(x-31,y-31,x+31,y+31)
            self.symbols.append(f'<g data-device="{escape(d.name,quote=True)}" data-kind="{d.kind}">')
            top,bot=("s","d") if d.kind=="pmos" else ("d","s")
            self.pin(d,top,gx,gy-4,"top");self.pin(d,bot,gx,gy+4,"bottom")
            self.pin(d,"g",gx+4,gy,"right");self.pin(d,"b",gx-4,gy,"left")
            self.line(x,y-40,x,y-15);self.line(x,y+15,x,y+40)
            for a,b in ((-15,-7),(-4,4),(7,15)):self.line(x,y+a,x,y+b)
            self.line(x+10,y-16,x+10,y+16);self.line(x+10,y,x+40,y)
            self.line(x-40,y,x,y)
            head,direction=(x-4,1) if d.kind=="nmos" else (x-19,-1)
            self.poly([(head-direction*6,y-4),(head,y),(head-direction*6,y+4)])
            self.text(x+13,y-23,d.name,"start")
            self.symbols.append("</g>")
            return
        if getattr(self,"conventional",False) and orient and d.kind in ("pmos","nmos") and orient[0]=="horizontal":
            _,left_net,gate_dir=orient
            x,y=gx*STEP,gy*STEP
            sign=-1 if gate_dir=="up" else 1
            left=next(r for r in ("d","s") if d.ports[r]==left_net)
            right=next(r for r in ("d","s") if r!=left)
            self.block(x-31,y-31,x+31,y+31)
            self.symbols.append(f'<g data-device="{escape(d.name,quote=True)}" data-kind="{d.kind}">')
            # Horizontal channel, insulated control above/below. Keep bulk
            # explicitly drawn and preserve actual D/S assignments.
            self.pin(d,left,gx-4,gy,"left");self.pin(d,right,gx+4,gy,"right")
            self.pin(d,"g",gx,gy+4*sign,"top" if sign<0 else "bottom")
            self.pin(d,"b",gx,gy-4*sign,"bottom" if sign<0 else "top")
            self.line(x-40,y,x-15,y);self.line(x+15,y,x+40,y)
            for a,b in ((-15,-7),(-4,4),(7,15)):self.line(x+a,y,x+b,y)
            self.line(x-16,y+10*sign,x+16,y+10*sign)
            self.line(x,y+40*sign,x,y+10*sign)
            self.line(x,y,x,y-40*sign)
            arrow=sign if d.kind=="nmos" else -sign
            self.poly([(x-4,y-12*sign-arrow*6),(x,y-12*sign),(x+4,y-12*sign-arrow*6)])
            self.text(x-19,y-16,d.name,"end")
            self.symbols.append("</g>")
            return
        explicit=(orient[1] if orient and orient[0]=="horizontal" else d.source.get("_presentation_horizontal"))
        if (getattr(self,"compact",False) and d.kind in ("C","R") and
                (explicit in ("a","b") or (d.kind=="C" and
                all(_classify(n,self.ports) not in RAIL for n in d.ports.values())))):
            left_roles=[explicit] if explicit in ("a","b") else [r for r,n in d.ports.items() if n in block.get("inputs",[])]
            if len(left_roles)==1:
                left=left_roles[0];right=next(r for r in d.ports if r!=left)
                x,y=gx*STEP,gy*STEP
                self.block(x-31,y-15,x+31,y+15)
                self.symbols.append(f'<g data-device="{escape(d.name,quote=True)}" data-kind="{d.kind}">')
                self.text(x,y-24,d.name,"middle")
                self.pin(d,left,gx-4,gy,"left")
                self.pin(d,right,gx+4,gy,"right")
                if d.kind=="C":
                    self.line(x-40,y,x-4,y)
                    self.line(x+4,y,x+40,y)
                    for off in (-4,4): self.line(x+off,y-12,x+off,y+12)
                else:
                    self.line(x-40,y,x-15,y);self.line(x+15,y,x+40,y)
                    self.poly([(x-15,y-6),(x+15,y-6),(x+15,y+6),(x-15,y+6),(x-15,y-6)])
                self.symbols.append("</g>")
                return
        if d.kind != "subckt":
            return super().device(d, gx, gy)
        x, y = gx * STEP, gy * STEP
        block = self.blocks[self.owner[d.name]]
        left=[]; right=[]; top=[]; bottom=[]
        sides={}
        if getattr(self,"presentation",False):
            from .presentation_slots import port_sides
            sides=port_sides(d.ports)
        for role,n in d.ports.items():
            cat=_classify(n,self.ports)
            if role in sides:
                {"left":left,"right":right,"top":top,"bottom":bottom}[sides[role]].append(role)
            elif cat=="power": top.append(role)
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


def _intrastage_slots(devs, ports, columns, parallel_aware=True):
    """Extract unambiguous series current paths before generic packing.
    
    A transistor channel or resistor is an edge, not its insulated gate.
    Branching paths stay separate; no invented source/drain swaps or
    arbitrary chain through a gate. Stack from supply toward ground.
    """
    top=defaultdict(list); bottom=defaultdict(list)
    # A complementary parallel channel is never a series current path,
    # even when the device drawings use opposite source/drain orientations.
    channels=defaultdict(list)
    for d in devs:
        if d.kind in ("pmos","nmos") and d.ports["d"]!=d.ports["s"]:
            channels[frozenset((d.ports["d"],d.ports["s"]))].append(d)
    parallel={d.name for group in channels.values()
              if {d.kind for d in group}=={"pmos","nmos"} for d in group}
    for d in devs:
        if parallel_aware and d.name in parallel:
            continue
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
        return placement(devs,columns,parallel_aware=parallel_aware)
    # Bias/divider stacks stay on the left, transistor stacks next.
    chains.sort(key=lambda row:(not all(dmap[n].kind=="R" for n in row),row))
    result=[]
    for col,row in enumerate(chains):
        result.extend((dmap[n],col,i) for i,n in enumerate(row))
    remaining=[d for d in devs if d.name not in claimed]
    for d,col,row in placement(remaining,columns,parallel_aware=parallel_aware):
        result.append((d,col+len(chains),row))
    return result


def _plan_slots(ds, ports, blocks, owner, graph, optimize, presentation=False, parallel_aware=False):
    # SCCs remain feedback metadata; each member gets a separate x interval.
    rank = {sid: i for i, sid in enumerate(blocks)}
    order = [sid for group in graph["columns"] for sid in sorted(group, key=rank.get)]
    by_stage = defaultdict(list)
    for d in ds:
        k = d["kind"] if d["kind"] in {"nmos", "pmos", "subckt"} else d["kind"].upper()
        by_stage[owner[d["name"]]].append(Device(d["name"], k, "", dict(d["pins"]), d))
    # A conservative tile accommodates the longest net name and instance name.
    extent = max([45 if optimize else 80] + [label_extent(n) for d in ds for n in [d["name"], *d["pins"].values()]] + [label_extent(sid) for sid in blocks])
    maxpins = max(len(d["pins"]) for d in ds)
    if presentation:
        from .presentation_slots import choose
        template=choose([d for group in by_stage.values() for d in group],ports,owner,extent,order)
        if template:
            name,template_slots,w,h=template
            # Stage label start is based on actual device extents.
            starts={sid:max(3,min(x for d,x,y in template_slots.values() if owner[d.name]==sid)-7) for sid in order}
            signal=defaultdict(list)
            for d,x,y in template_slots.values():
                for n in set(d.ports.values()):
                    if _classify(n,ports) not in RAIL:signal[n].append(y)
            cost=sum(abs(a-b) for ys in signal.values() for i,a in enumerate(ys) for b in ys[i+1:])*2
            return template_slots, order, starts, 18, 16, w, h, cost,cost,name
    dx = max(18, ceil((2*extent + 100)/STEP), 4*maxpins+4 if any(d["kind"]=="subckt" for d in ds) else 0)
    dy = max(16, 4*ceil(maxpins/2)+10) if optimize and not any(d["kind"]=="subckt" for d in ds) else max(22, 4*ceil(maxpins/2)+18)
    lx = ceil((extent+60)/STEP)
    if presentation:
        # Preserve worst-case label width and symbol envelopes; remove only
        # redundant tile margins. Routing and visible label audits still gate.
        dx=max(14,ceil((2*extent+75)/STEP),maxpins*3+6 if any(d["kind"]=="subckt" for d in ds) else 0)
        dy=max(13,4*ceil(maxpins/2)+6) if not any(d["kind"]=="subckt" for d in ds) else max(17,4*ceil(maxpins/2)+12)
    left = lx + (5 if presentation else 12)
    starts, rows, slots = {}, {}, {}
    for sid in order:
        starts[sid] = left
        local=by_stage[sid]
        front=[d for d in local if optimize and d.kind=="C" and
               all(_classify(n,ports) not in RAIL for n in d.ports.values()) and
               sum(n in blocks[sid].get("inputs",[]) for n in d.ports.values())==1]
        rest=[d for d in local if d not in front]
        items = _intrastage_slots(rest,ports,2 if len(local) < 8 else 3,parallel_aware)
        if front:
            # Put input coupling devices before the current-path columns.
            # Align each with the device which consumes its internal signal.
            items=[(d,c+len(front),r) for d,c,r in items]
            for c,d in enumerate(sorted(front,key=lambda x:x.name)):
                signals=set(d.ports.values())-set(blocks[sid].get("inputs",[]))
                neighbors=[(0 if m.kind in ("nmos","pmos") else 1,r,m.name)
                           for m,_,r in items if signals & set(m.ports.values())]
                items.append((d,c,min(neighbors)[1] if neighbors else 0))
        ww = (max(c for _,c,_ in items)+1)*dx
        rows[sid] = max(r for _,_,r in items)+1
        for dev, c, r in items:
            slots[dev.name] = (dev, left+c*dx+(4 if presentation else lx), (16 if presentation else 20)+r*dy)
        left += ww + (3 if presentation else 6)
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
            ny=min(range(base[name]-(1 if presentation else 3),base[name]+(2 if presentation else 4)),key=lambda t:(cost(name,t),abs(t-y),t))
            slots[name]=(dev,x,ny)
    final_cost=sum(cost(n,y) for n,(_,_,y) in slots.items())
    if presentation:
        height=max(34,max(y for _,_,y in slots.values())+12,18+8*max(map(len,ports.values())))
        width=max(left+max(3,lx-3),20+max(len(ports["power"]),len(ports["ground"]))*dx,
                  max(x for _,x,_ in slots.values())+lx+8)
    else:
        height=max(42, 23 + max(rows.values())*dy, 18+8*max(map(len,ports.values())))
        width=max(left+lx+4, 20+max(len(ports["power"]),len(ports["ground"]))*dx)
    return slots, order, starts, dx, dy, width, height, initial_cost,final_cost,"generic"


def _local_named_routes(drawing, routed, named_nets, owner):
    """Join nearby rails/high-fanout signals *after* ordinary signals.

    A stage-local rail island is intentional; long shared rails remain exact
    named schematic nets. Do not span an entire 128-stage drawing or cross
    an existing signal. A failed local connection retains a true net label.
    """
    terminal_points = {p.point for p in drawing.pins}
    used = {p for edges in routed.values() for e in edges for p in e}
    by_net_stage = defaultdict(set)
    for p in drawing.pins:
        if p.net in named_nets and p.device in owner:
            by_net_stage[p.net, owner[p.device]].add(p.point)
    # Bound the complete pair search within a stage with hundreds of pins.
    # Local groups remain logically connected by exact names.
    clusters=[]
    for (net,sid), points in sorted(by_net_stage.items()):
        ordered=sorted(points)
        clusters.extend((net,sid,set(ordered[i:i+16])) for i in range(0,len(ordered),16))
    for net, sid, points in clusters:
        if len(points) < 2:
            continue
        islands = [{p} for p in sorted(points)]
        edges = set()
        attempts = 0
        while len(islands) > 1 and attempts < 24:
            # Prefer nearest real wire endpoints, not a synthetic centroid.
            pairs = []
            for i, a in enumerate(islands):
                for j in range(i+1, len(islands)):
                    b = islands[j]
                    dist, u, v = min((abs(u[0]-v[0])+abs(u[1]-v[1]),u,v)
                                     for u in a for v in b)
                    if dist <= 32:
                        pairs.append((dist,i,j,u,v))
            joined = False
            for _,i,j,u,v in sorted(pairs):
                if attempts >= 24:
                    break
                attempts += 1
                a,b = islands[i], islands[j]
                others = set().union(*(c for k,c in enumerate(islands) if k not in (i,j)))
                # Forbid unrelated islands, including same-net points in other stages.
                blocked = (drawing.blocked | terminal_points | used | others) - {u}
                path = _search(u, b, blocked | (a-{u}), drawing.w, drawing.h, 46)
                if path is None:
                    path = _search(v, a, (blocked | (b-{v})) - {v}, drawing.w, drawing.h, 46)
                if path is None: continue
                for x,y in zip(path,path[1:]):
                    edges.add(tuple(sorted((x,y))))
                a.update(b,path)
                islands.pop(j)
                joined = True
                break
            if not joined: break
        if edges:
            routed.setdefault(net,set()).update(edges)
            used.update(p for e in edges for p in e)
    return routed


def _connect_explicit_ports(drawing, routed, boundary, rail_nets):
    """Connect the *real* port to its own net, never a decorative rail.

    Route a horizontal supply tap first where it can reach a real terminal
    without crossing keepouts. Any remaining island keeps its exact label.
    All segments go through the existing independent grid validator.
    """
    pins=defaultdict(set)
    for p in drawing.pins: pins[p.net].add(p.point)
    allpoints=set().union(*pins.values())
    def foreign(net):
        return {p for n,es in routed.items() if n!=net for e in es for p in e}
    def island(net,p):
        return next(c for c in _components(pins[net],routed.get(net,set())) if p in c)
    def line(a,b):
        if a[0]!=b[0] and a[1]!=b[1]:raise ValueError("not orthogonal")
        dx=(b[0]>a[0])-(b[0]<a[0]);dy=(b[1]>a[1])-(b[1]<a[1])
        length=abs(b[0]-a[0])+abs(b[1]-a[1])
        return [(a[0]+i*dx,a[1]+i*dy) for i in range(length+1)]
    def join(n,start,goals,want_rail=False):
        if not goals or start in goals:return False
        occupied=drawing.blocked | allpoints | foreign(n)
        same={p for e in routed.get(n,set()) for p in e}
        # Do not wander through a different disconnected island of the same net.
        blocked=(occupied | same)-{start}
        path=None
        # A real horizontal supply wire attached to the actual port, then a
        # downward/upward tap. Try exact terminal or existing wire endpoints.
        if want_rail:
            for target in sorted(goals,key=lambda q:(abs(q[0]-start[0])+abs(q[1]-start[1]),q))[:24]:
                bend=(target[0],start[1])
                candidate=line(start,bend)+line(bend,target)[1:]
                if len(candidate)>1 and all(1<=x<drawing.w-1 and 1<=y<drawing.h-1 and ((x,y) not in blocked or (x,y)==target) for x,y in candidate[1:]):
                    path=candidate;break
        if path is None:
            distance=min(abs(start[0]-q[0])+abs(start[1]-q[1]) for q in goals)
            if distance>120:return False
            path=_search(start,goals,blocked,drawing.w,drawing.h,min(160,distance+56))
        if path is None:return False
        routed.setdefault(n,set()).update(tuple(sorted((a,b))) for a,b in zip(path,path[1:]))
        return True
    # First link each boundary port to an existing real terminal or island.
    for p,cat,n in sorted(boundary,key=lambda q:(q[1] not in RAIL,q[2],q[0].point)):
        current=island(n,p.point)
        if len(current & pins[n])==1:
            goals=set().union(*(c for c in _components(pins[n],routed.get(n,set())) if p.point not in c))
            join(n,p.point,goals,cat in RAIL)
    # On short, compact circuits grow the same electrically connected rail
    # toward other islands; no blind full-width line without a real endpoint.
    for p,cat,n in boundary:
        if cat not in RAIL or len(pins[n])>20:continue
        for _ in range(8):
            current=island(n,p.point)
            if len(current & pins[n])<2:break
            others=[c for c in _components(pins[n],routed.get(n,set())) if p.point not in c]
            if not others:break
            candidates=sorted((min(abs(u[0]-v[0])+abs(u[1]-v[1]) for u in current),v) for c in others for v in c & pins[n])
            if not any(join(n,v,current) for _,v in candidates[:8]):break
    return routed


def plan(spec,optimize=True,*,presentation=None):
    """Choose a presentation candidate only after independent geometry checks.
    Large or long-name drawings retain scalable stage-local behavior.
    Explicit presentation=True is useful for independent candidate evaluation.
    """
    if not optimize or presentation is False:
        return _plan(spec,optimize,False)
    if presentation=="conventional":
        return _plan(spec,True,True,convention=True)
    if presentation is None and len(spec["devices"])<=32:
        try:
            return _plan(spec,True,True,convention=True)
        except ValueError:
            pass  # unsupported or not geometrically admissible; no fake pass
    if presentation is True:
        return _plan(spec,True,True,parallel_aware=len(spec["devices"])<=16)
    reference,svg0=_plan(spec,True,False)
    if len(spec["devices"])>32 or len(spec["stages"])>12 or any(label_extent(n)>180 for d in spec["devices"] for n in d["pins"].values()):
        return reference,svg0
    a=reference["metrics"]; candidates=[]
    # A shared-node two-TG latch has competing control, supply and feedback
    # paths. Test alternative orders even when both supply boundary dots are
    # already wired. Only for small true parallel-channel stages.
    channels=defaultdict(set)
    owner={n:b["id"] for b in spec["stages"] for n in b["devices"]}
    for d in spec["devices"]:
        if d["kind"] in ("pmos","nmos") and d["pins"]["d"]!=d["pins"]["s"]:
            channels[(owner[d["name"]],frozenset((d["pins"]["d"],d["pins"]["s"])))].add(d["kind"])
    per_stage=defaultdict(int)
    for (sid,_),kinds in channels.items():
        if kinds=={"pmos","nmos"}:per_stage[sid]+=1
    latch_alternative=len(spec["devices"])<=16 and any(n>=2 for n in per_stage.values())
    parallel_aware=len(spec["devices"])<=16 and bool(per_stage)
    def accepted(b):
        # Exact same identities are enforced by both plans. Respect existing
        # routing coverage while rewarding real connected boundary ports.
        admissible=(b["wired_source_terminals"]>=a["wired_source_terminals"]-max(1,a["wired_source_terminals"]//12)
                    and b["logical_islands"]<=a["logical_islands"]+max(1,a["logical_islands"]//20)
                    and b["wired_boundary_ports"]>=a["wired_boundary_ports"]
                    and b["wired_rail_ports"]>=a["wired_rail_ports"])
        improve=(b["canvas_area_px2"]<=.92*a["canvas_area_px2"] or b["wired_rail_ports"]>a["wired_rail_ports"]
                 or b["logical_islands"]<a["logical_islands"])
        return admissible and improve
    normal=None
    try:
        normal=_plan(spec,True,True,parallel_aware=parallel_aware)
        if accepted(normal[0]["metrics"]):candidates.append(normal)
    except ValueError:
        pass
    if normal is None or normal[0]["metrics"]["wired_rail_ports"]<normal[0]["metrics"]["rail_ports"] or latch_alternative:
        try:
            alternative=_plan(spec,True,True,True,parallel_aware=parallel_aware)
            if accepted(alternative[0]["metrics"]):candidates.append(alternative)
        except ValueError:
            pass
    if normal is None or latch_alternative or all(pair[0]["metrics"]["wired_boundary_ports"]<pair[0]["metrics"]["boundary_ports"] for pair in candidates):
        try:
            alternative=_plan(spec,True,True,True,True,parallel_aware=parallel_aware)
            if accepted(alternative[0]["metrics"]):candidates.append(alternative)
        except ValueError:
            pass
    def quality(pair):
        b=pair[0]["metrics"]
        return (-b["wired_rail_ports"],-b["wired_boundary_ports"],b["logical_islands"],
                -b["wired_source_terminals"],b["canvas_area_px2"],b["wire_length_px"])
    return min(candidates,key=quality) if candidates else (reference,svg0)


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


def audit_conventional(svg, drawing, routed, groups, islands, boundary, skeleton, rail_nets):
    """Strict visual/topological gate independent of compactness proxy."""
    counts=defaultdict(int)
    for i in islands:counts[i["net"]]+=1
    split={n for n,k in counts.items() if k>1}
    allowed=skeleton.named_nets | rail_nets
    if split-allowed:raise ValueError("Convention split critical signal: "+str(sorted(split-allowed)))
    term_points={p.point for p in drawing.pins}
    for n,ss in routed.items():
        deg=defaultdict(int)
        for a,b in ss:deg[a]+=1;deg[b]+=1
        if any(k==1 and p not in term_points for p,k in deg.items()):
            raise ValueError("Convention has a dangling wire")
    for p,_,n in boundary:
        if not any(i["net"]==n and list(p.point) in i["terminals"] and len(i["terminals"])>1 for i in islands):
            raise ValueError("Convention has an isolated boundary port")
    # Independent rendered text geometry, including wires through visible
    # labels. Avoid treating a disconnected label as a drawn connection.
    root=ET.fromstring(svg);ns="{http://www.w3.org/2000/svg}"
    segments=[(float(e.get("x1")),float(e.get("y1")),float(e.get("x2")),float(e.get("y2")))
              for e in root.iter(ns+"line") if e.get("class")=="wire"]
    for t in root.iter(ns+"text"):
        x,y=float(t.get("x")),float(t.get("y"))
        w=label_extent(t.text or "");a=t.get("text-anchor")
        l=x-(w if a=="end" else w/2 if a=="middle" else 0)
        if l<0 or l+w>drawing.w*STEP or y-13<0 or y+3>drawing.h*STEP:
            raise ValueError("Convention text clipped: "+str(t.text))
        if any(min(x1,x2)<l+w and max(x1,x2)>l and min(y1,y2)<y+2 and max(y1,y2)>y-13 for x1,y1,x2,y2 in segments):
            raise ValueError("Convention wire through text: "+str(t.text))
    return {"critical_signal_islands":"ONE_PER_NET","intentional_named_nets":sorted(split),
            "all_boundary_ports_wired":True,"dangling_wire_ends":0,"wire_text_overlap":0,"text_clipping":0}


def _plan(spec, optimize=True, presentation=False, rail_first=False, boundary_first=False, parallel_aware=False, convention=False):
    ds, ports, blocks, owner, graph = validate(spec)
    slots, order, starts, dx, dy, width, height, initial_cost,final_cost,template_name = _plan_slots(ds,ports,blocks,owner,graph,optimize,presentation,parallel_aware)
    skeleton=None
    if convention:
        from .conventional_templates import build
        skeleton=build([Device(d["name"],d["kind"] if d["kind"] in ("pmos","nmos","subckt") else d["kind"].upper(),"",dict(d["pins"]),d) for d in ds],ports,owner,order)
        if skeleton is None:raise ValueError("No exact conventional template")
        if not skeleton.complete() or set(skeleton.boundaries)!={(k,n) for k,ns in ports.items() for n in ns}:
            raise ValueError("Convention missing device or boundary")
        slots,width,height,template_name=skeleton.slots,skeleton.width,skeleton.height,skeleton.name
        initial_cost=final_cost=0
    drawing = StageDrawing(width,height,())
    drawing.conventional=bool(skeleton)
    drawing.display_names=getattr(skeleton,"display_names",{}) if skeleton else {}
    drawing.blocks,drawing.owner,drawing.ports=blocks,owner,ports
    drawing.compact=optimize
    drawing.presentation=presentation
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
        used_port_rows=[]
        candidate_rows={}
        if presentation and cat in ("inputs","outputs") and ns:
            # Assign all labels jointly, in target-height order, reserving
            # enough remaining rows. Greedy assignment could exhaust space
            # and silently fall back to a colliding default row.
            peers={n:min((p for p in source_pins if p.net==n),
                         key=lambda p:(p.point[0] if cat=="inputs" else -p.point[0],p.point[1])).point[1] for n in ns}
            ordered=sorted(ns,key=lambda n:(peers[n],n))
            spacing=3 if len(ds)==1 and ds[0]["kind"]=="subckt" else 8
            prev=14-spacing
            for j,n in enumerate(ordered):
                lo=max(14,prev+spacing);hi=height-9-spacing*(len(ordered)-1-j)
                if lo>hi:raise ValueError("Insufficient rows for every boundary label")
                y=min(max(peers[n],lo),hi)
                candidate_rows[n]=y;prev=y
        for i,n in enumerate(ns):
            if cat=="power":
                x,y,side=10+i*dx,3,"right"
            elif cat=="ground":
                x,y,side=10+i*dx,height-4,"right"
            elif cat=="inputs":
                x,y,side=ceil((label_extent(n)+25)/STEP),14+i*8,"left"
            else:
                x,y,side=width-ceil((label_extent(n)+25)/STEP),14+i*8,"right"
            if presentation and n in candidate_rows:
                y=candidate_rows[n]
            elif optimize and cat in ("inputs","outputs"):
                peers=[p for p in source_pins if p.net==n]
                peer=min(peers,key=lambda p:(p.point[0] if cat=="inputs" else -p.point[0],p.point[1]))
                admissible=[r for r in range(14,height-8) if all(abs(r-old)>=8 for old in used_port_rows)]
                if admissible:
                    y=min(admissible,key=lambda r:(abs(r-peer.point[1]),r))
                used_port_rows.append(y)
            if skeleton:
                x,y=skeleton.boundaries[cat,n]
            # Distinct identity outside the source device namespace.
            dummy=Device(f"@PORT:{cat}:{i}", "port", "", {cat:n}, {})
            p=drawing.pin(dummy,cat,x,y,side)
            boundary.append((p,cat,n))
    # Reserve title rows, not routing corridors between columns.
    if not skeleton:
        for sid in order:
            drawing.text(starts[sid]*STEP+20,100,sid, "start","stage-name")
    rail_nets={p.net for p in drawing.pins if _classify(p.net,ports) in RAIL}
    # Route directly onto same-net islands, not an arbitrary fixed point.
    if skeleton:
        routed=defaultdict(set)
        for net,points in skeleton.paths:
            for a,b in zip(points,points[1:]):
                if a[0]!=b[0] and a[1]!=b[1]:raise ValueError("Non-orthogonal conventional route")
                dx=(b[0]>a[0])-(b[0]<a[0]);dy=(b[1]>a[1])-(b[1]<a[1])
                for i in range(abs(b[0]-a[0])+abs(b[1]-a[1])):
                    x,y=a[0]+i*dx,a[1]+i*dy;q=(x+dx,y+dy)
                    if not all(0<=u<width and 0<=v<height for u,v in ((x,y),q)):raise ValueError("Route outside canvas")
                    routed[net].add(tuple(sorted(((x,y),q))))
    else:
        prior=None
        if presentation and (rail_first or boundary_first):
            prior=_connect_explicit_ports(drawing,{},boundary if boundary_first else [b for b in boundary if b[1] in RAIL],rail_nets)
        routed=route(drawing,rail_nets,max_distance=76,max_cost=100,prior=prior)
        if optimize:
            counts=defaultdict(int)
            for p in drawing.pins: counts[p.net]+=1
            named=rail_nets | {n for n,c in counts.items() if c>20}
            routed=_local_named_routes(drawing,routed,named-set(prior or {}),owner)
        if presentation:
            routed=_connect_explicit_ports(drawing,routed,boundary,rail_nets)
    validate_wires(drawing,routed)
    groups=defaultdict(set)
    for p in drawing.pins: groups[p.net].add(p.point)
    labels=set(); islands=[]
    port_points={p.point for p,_,_ in boundary}
    wired=set()
    for n,points in sorted(groups.items()):
        for component in _components(points,routed.get(n,set())):
            terms=component & points
            if not terms:
                raise ValueError("Net island with no terminal")
            anchor=min(terms & port_points or terms)
            labels.add((n,anchor))
            if len(terms)>1: wired.update((n,p) for p in terms)
            islands.append({"net":n,"terminals":[list(p) for p in sorted(terms)],"label":list(anchor)})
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
        mode="wired" if (p.net,p.point) in wired else "label"
        ends.append(f'<g {attr} data-mode="{mode}" data-net="{escape(p.net,quote=True)}" data-x="{x*STEP}" data-y="{y*STEP}">')
        if mode=="label" or p.point in port_points:
            ends.append(f'<circle class="terminal" cx="{x*STEP}" cy="{y*STEP}" r="2.5"/>')
        if (p.net,p.point) in labels or p.point in port_points:
            ends.append(drawing.port_labels[p])
        ends.append('</g>')
    svg=(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width*STEP} {height*STEP}" width="{width*STEP}" height="{height*STEP}">'
         '<style>.sym{stroke:#273c4e;stroke-width:1.5;fill:none}.sym-t,.net-t,.stage-name{font:13px monospace;fill:#26384b}.net-t{fill:#087c90}.stage-name{font-weight:bold;fill:#345b9a}.wire{stroke:#087c90;stroke-width:1.6;stroke-linecap:round;fill:none}.terminal,.dot{fill:#087c90}</style>'
         '<rect width="100%" height="100%" fill="#f7fbfe"/>'+"".join(wires+drawing.symbols+dots+drawing.labels+ends)+"</svg>")
    visible_labels=audit_labels(svg)
    conventional_audit=audit_conventional(svg,drawing,routed,groups,islands,boundary,skeleton,rail_nets) if skeleton else None
    result={"kind":"stage_schematic","presentation_candidate":presentation,"presentation_template":template_name,"rail_first":rail_first,"boundary_first":boundary_first,"parallel_aware":parallel_aware, "stage_order":order,"feedback_groups":graph["feedback_groups"],
            "coordinates":{n:[x*STEP,y*STEP] for n,(_,x,y) in slots.items()},
            "source_terminals":[{"device":p.device,"role":p.role,"net":p.net,"point":list(p.point)} for p in source_pins],
            "boundary_ports":[{"role":cat,"net":n,"point":list(p.point)} for p,cat,n in boundary],
            "source_devices":ds,"net_segments":edges,"net_islands":islands,"topology_diagnostics":diagnose(ds,ports),
            "routing_memory":{"stage_order":order,"net_lanes":graph["net_lanes"],"occupied_grid":[list(p) for p in sorted({tuple(e[k]) for e in edges for k in ("a","b")})]},
            "metrics":{"devices":len(ds),"source_terminals":len(source_pins),"boundary_ports":len(boundary),
                       "wire_segments":len(edges),"wire_length_px":STEP*len(edges),
                       "canvas_area_px2":width*height*STEP*STEP,
                       "wired_boundary_ports":sum((p.net,p.point) in wired for p,_,_ in boundary),
                       "wired_rail_ports":sum((p.net,p.point) in wired for p,cat,_ in boundary if cat in RAIL),
                       "rail_ports":sum(cat in RAIL for _,cat,_ in boundary),
                       "wired_source_terminals":sum(any(p.point in e for e in routed.get(p.net,())) for p in source_pins),
                       "logical_islands":len(islands),"visible_labels":visible_labels,"initial_alignment_cost":initial_cost,"final_alignment_cost":final_cost},
            "verification":{"source_terminal_map":"EXACT","grid_wires":"VALIDATED","cross_net_wire_intersections":0,"conservative_text_overlap":0,
                            "physical_layout":"NOT_GENERATED","drc":"NOT_RUN","lvs":"NOT_RUN","pex":"NOT_RUN"}}
    if conventional_audit:
        result["conventional_audit"]=conventional_audit
        result["display_instance_names"]=dict(drawing.display_names)
    return result,svg


def report_html(result, svg, baseline, baseline_svg, view_links=""):
    """Standalone inspection of the actual same-engine outputs."""
    metrics = "".join(
        f"<tr><td>{escape(k)}</td><td>{baseline['metrics'][k]}</td><td>{v}</td></tr>"
        for k,v in result["metrics"].items())
    findings="".join(f"<li>{escape(f['severity'])}: {escape(f['code'])} {escape(str(f['device'] or ''))} {escape(str(f['net'] or ''))}</li>"
                     for f in result["topology_diagnostics"]["findings"])
    audit=result.get("conventional_audit")
    style_note=("<p><strong>按电路拓扑生成：</strong>主要信号网均为单一连续实线，所有边界已连接。"
                "仅电源、已明确识别的时钟或偏置允许同名标签分隔；仍需原生电气核验。</p>"
                if audit else "<p><strong>通用预览：</strong>没有通过专用电路图面规范门槛，不能视为提交用正式原理图。</p>")
    aliases=result.get("display_instance_names",{})
    rows=[]
    for d in result["source_devices"]:
        values={k:d[k] for k in ("reference_params","params","parameters","w","l","value","model","reference_master") if k in d}
        if values or d["name"] in aliases:
            rows.append("<tr><td>"+escape(d["name"])+"</td><td>"+escape(aliases.get(d["name"],d["name"]))+
                        "</td><td>"+escape(json.dumps(values,ensure_ascii=False,sort_keys=True))+"</td></tr>")
    value_table=("<h2>来源器件参数与实例全名（非实机回读）</h2><p>原样显示来源已有字段，不补猜器件值；"
                 "reference_params 是参考/报告数据。</p><table><thead><tr><th>源实例全名</th><th>图面标识</th>"
                 "<th>已提供参数 / 模型</th></tr></thead><tbody>"+"".join(rows)+"</tbody></table>") if rows else ""
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>CMOS Studio | 逐级几何检查</title><style>
body{font:15px system-ui;margin:18px;background:#0d192a;color:#edf5ff}main{max-width:1440px;margin:auto}header,p{max-width:950px}
button{font:inherit;background:#233e5c;color:inherit;border:1px solid #65819b;padding:7px 12px;border-radius:6px;cursor:pointer}
button[aria-pressed=true]{background:#126b69}#canvas{overflow:auto;background:#f7fbfe;border-radius:8px;max-height:72vh}
#canvas svg{display:block;width:auto;height:auto}table{border-collapse:collapse;margin:10px 0}td,th{border:1px solid #49627b;padding:5px 14px;text-align:left}
small{color:#b4cde5}</style><main><header><h1>逐级布局 · 实际 Python 求解结果</h1>
<p>仅原理图几何；同名标签连接逻辑网络，未生成物理金属，DRC / LVS / PEX 均未执行。</p>"""+style_note+"""</header>
<div style="display:flex;gap:8px;flex-wrap:wrap"><button id="opt" aria-pressed="true">优化后</button><button id="base" aria-pressed="false">优化前</button>
<button id="smaller">− 缩小</button><button id="larger">+ 放大</button><button id="fit">适应窗口</button></div>
<div id="canvas">"""+svg+"""</div><template id="before">"""+baseline_svg+"""</template><template id="after">"""+svg+"""</template>
"""+view_links+value_table+"""<h2>实际指标对照</h2><table><thead><tr><th>指标</th><th>优化前</th><th>优化后</th></tr></thead><tbody>"""+metrics+"""</tbody></table>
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
    selected = "conventional_audit" in candidate or key(candidate) <= key(baseline)
    result,svg=(candidate,candidate_svg) if selected else (baseline,baseline_svg)
    result=dict(result,optimization={"candidate_selected":selected,
               "selection_order":(["strict_conventional_audit"] if "conventional_audit" in candidate else ["logical_islands","-wired_source_terminals","wire_length_px","final_alignment_cost"]),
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
    return {"svg":str(p/"schematic.svg"),"plan":str(p/"layout_plan.json"),"review":str(p/"review.html"),"verification":result["verification"],"metrics":result["metrics"],
            "conventional_audit":result.get("conventional_audit")}


if __name__=="__main__":
    import argparse
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("spec",type=Path)
    cli.add_argument("--out",type=Path,required=True)
    args=cli.parse_args()
    print(json.dumps(export(json.loads(args.spec.read_text(encoding="utf-8")),args.out),ensure_ascii=False,indent=2))
