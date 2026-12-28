"""Netlist-first schematic rendering (no EDA or Graphviz dependency).

Coordinates use a 10 px orthogonal grid. A wire belongs to exactly one net.
Route nearby terminals into disjoint same-net islands; every island has an
explicit net label. Cross-net intersections and symbol/label collisions are forbidden.
Operating-point values never participate in placement or connectivity.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import count
from math import ceil, floor, isqrt
from html import escape

from .units import eng

STEP = 10
FONT = 13
DIRS = ((1, 0), (0, 1), (-1, 0), (0, -1))


def esc(value):
    return escape(str(value), quote=True)


def net(value):
    name = str(value).lower()
    return "0" if name in ("0", "gnd") else name


@dataclass(frozen=True)
class Pin:
    device: str
    role: str
    net: str
    point: tuple[int, int]
    side: str


@dataclass
class Device:
    name: str
    kind: str
    detail: str
    ports: dict
    source: dict


def devices(circ):
    result, warnings = [], []
    for m in circ.get("moses", []):
        kind = str(m["type"]).lower()
        if kind not in ("nmos", "pmos"):
            warnings.append(f"{m['name']}: unknown MOS type {kind}; schematic omitted")
            continue
        detail = f"{m['w'] * 1e6:.3g}/{m['l'] * 1e6:.3g} µm"
        mult = m.get("nf", 1) * m.get("m", 1)
        if mult != 1:
            detail += f" ×{mult:g}"
        result.append(Device(m["name"], kind, detail,
                             {p: net(m[p]) for p in ("d", "g", "s", "b")}, m))
    for e in circ.get("elems", []):
        k = e["kind"].upper()
        # Old result JSON stores only a,b; do not invent missing control nets.
        ns = e["nodes"] if "nodes" in e else [e["a"], e["b"]]
        roles = ("a", "b", "ctrl+", "ctrl-") if k in ("E", "G") else ("a", "b")
        if k not in ("R", "C", "L", "V", "I", "E", "G", "F", "H") or len(ns) != len(roles):
            warnings.append(f"{e['name']}: incomplete/unsupported terminals; regenerate analysis")
            continue
        if k in ("F", "H") and not e.get("vname"):
            warnings.append(f"{e['name']}: missing controlling source; regenerate analysis")
            continue
        if k in ("R", "C", "L"):
            detail = eng(e["value"], {"R": "Ω", "C": "F", "L": "H"}[k])
        elif k in ("V", "I"):
            detail = eng(e.get("dc", 0), "V" if k == "V" else "A")
        else:
            detail = f"{k} ×{e.get('gain', 0):g}"
            if k in ("F", "H"):
                detail += f" ({e['vname']})"
        result.append(Device(e["name"], k, detail, dict(zip(roles, map(net, ns))), e))
    return result, warnings


def placement(ds, cols, *, parallel_aware=False):
    """Prefer matched PMOS/NMOS drain columns; preserve source/drain semantics.

    This is a heuristic, not topology inference. Unmatched devices are
    packed deterministically; the router and validation do not depend on it.
    """
    p = sorted((d for d in ds if d.kind == "pmos"), key=lambda d: d.name)
    n = sorted((d for d in ds if d.kind == "nmos"), key=lambda d: d.name)
    other = sorted((d for d in ds if d.kind not in ("pmos", "nmos")),
                   key=lambda d: (d.kind in ("I", "V"), d.name))
    pairs = []
    for d in p:
        # Parallel transmission devices share both channel endpoints; an
        # inverter shares drain and gate. Prefer these actual relations over
        # a bare shared drain (e.g. two TGs on the same latch node).
        def rank(m):
            a,b=d.ports,m.ports
            same_channel=({a["d"],a["s"]}=={b["d"],b["s"]} and a["d"]!=a["s"])
            same_dr=a["d"]==b["d"]
            return (0 if same_channel and same_dr else 1 if same_channel else
                    2 if same_dr and a["g"]==b["g"] else 3 if same_dr else 4,m.name)
        if parallel_aware:
            candidates=[m for m in n if rank(m)[0]<4]
            match=min(candidates,key=rank) if candidates else None
        else:
            match=next((m for m in n if m.ports["d"]==d.ports["d"]),None)
        pairs.append((d, match))
        if match:
            n.remove(match)
    pairs.extend((None, d) for d in n)
    slots = []
    row = 0
    for i in range(0, len(pairs), cols):
        group = pairs[i:i + cols]
        has_p = any(a for a, _ in group)
        has_n = any(b for _, b in group)
        for col, (a, b) in enumerate(group):
            if a:
                slots.append((a, col, row))
            if b:
                slots.append((b, col, row + int(has_p)))
        row += int(has_p) + int(has_n)
    # Keep components near the circuitry they serve. Testbench/bias sources
    # follow passive components; no voltage- or name-based change of topology.
    used = {(c, r) for _, c, r in slots}
    for d in other:
        signals = set(d.ports.values()) - {"0", "vdd", "vss", "vcc", "vee"}
        neighbors = [(c, r, set(m.ports.values())) for m, c, r in slots]
        linked = [n for n in signals if any(n in ns for _, _, ns in neighbors)]
        last = max((r for _, r in used), default=-1)
        candidates = [(c, r) for r in range(last + 2) for c in range(cols) if (c, r) not in used]
        def score(pos):
            c, r = pos
            if not linked:
                return (r, c)
            cost = sum(min(abs(c-a) + abs(r-b) for a, b, ns in neighbors if n in ns) for n in linked)
            return (cost + .15 * r, r, c)
        c, r = min(candidates, key=score)
        used.add((c, r))
        slots.append((d, c, r))
    return slots


def label_extent(text):
    # Conservative, including wide CJK characters and long hierarchical names.
    return sum(FONT if ord(c) > 127 else FONT * .72 for c in text)


class Drawing:
    def __init__(self, w, h, outs=()):
        self.w, self.h = w, h
        self.outs = set(outs)
        self.blocked = set()
        self.pins = []
        self.symbols, self.labels = [], []
        self.port_labels = {}

    def block(self, a, b, c, d):
        for x in range(ceil(a / STEP), floor(c / STEP) + 1):
            for y in range(ceil(b / STEP), floor(d / STEP) + 1):
                self.blocked.add((x, y))

    def line(self, x1, y1, x2, y2, cls="sym", **attrs):
        extra = "".join(f' {k.replace("_", "-")}="{esc(v)}"' for k, v in attrs.items())
        self.symbols.append(f'<line class="{cls}" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}"{extra}/>')

    def text(self, x, y, s, anchor="start", cls="sym-t", target=None):
        w = label_extent(s)
        left = x - (w if anchor == "end" else w / 2 if anchor == "middle" else 0)
        self.block(left - 2, y - FONT - 2, left + w + 2, y + 4)
        tag = f'<text class="{cls}" font-size="{FONT}" x="{x}" y="{y}" text-anchor="{anchor}">{esc(s)}</text>'
        if target is not None:
            self.port_labels[target] = tag
        else:
            self.labels.append(tag)

    def circle(self, x, y, r, cls="sym"):
        self.symbols.append(f'<circle class="{cls}" cx="{x}" cy="{y}" r="{r}"/>')

    def poly(self, points, cls="sym"):
        p = " ".join(f"{x},{y}" for x, y in points)
        self.symbols.append(f'<polyline class="{cls}" points="{p}"/>')

    def pin(self, d, role, x, y, side):
        p = Pin(d.name, role, d.ports[role], (x, y), side)
        self.pins.append(p)
        px, py = x * STEP, y * STEP
        # Net label appears attached beside the terminal, not on a wire crossing.
        name = "0 (GND)" if p.net == "0" else p.net
        name += " (OUT)" if p.net in self.outs else ""
        if side == "left":
            self.text(px - 5, py - 5, name, "end", "net-t", p)
        else:
            self.text(px + 5, py - 5 if side == "right" else py + 4,
                      name, "start", "net-t", p)
        return p

    def device(self, d, gx, gy):
        x, y = gx * STEP, gy * STEP
        self.block(x - 31, y - 31, x + 31, y + 31)
        self.symbols.append(f'<g data-device="{esc(d.name)}" data-kind="{esc(d.kind)}">')
        self.text(x - 12, y - 23, d.name, "end")
        self.text(x + 13, y + 26, d.detail)
        k = d.kind
        if k in ("pmos", "nmos"):
            top, bot = ("s", "d") if k == "pmos" else ("d", "s")
            self.pin(d, top, gx, gy - 4, "top")
            self.pin(d, bot, gx, gy + 4, "bottom")
            self.pin(d, "g", gx - 4, gy, "left")
            self.pin(d, "b", gx + 4, gy, "right")
            # Four-terminal MOS with insulated gate and segmented channel.
            self.line(x, y - 40, x, y - 15)
            self.line(x, y + 15, x, y + 40)
            for a, b in ((-15, -7), (-4, 4), (7, 15)):
                self.line(x, y + a, x, y + b)
            self.line(x - 10, y - 16, x - 10, y + 16)
            self.line(x - 40, y, x - 10, y)
            self.line(x, y, x + 40, y)
            head, direction = (x + 4, -1) if k == "nmos" else (x + 19, 1)
            self.poly([(head - direction * 6, y - 4), (head, y),
                       (head - direction * 6, y + 4)])
            self.text(x + 13, y - 17, "PMOS" if k == "pmos" else "NMOS")
        else:
            self.pin(d, "a", gx, gy - 4, "top")
            self.pin(d, "b", gx, gy + 4, "bottom")
            if k == "R":
                self.line(x, y - 40, x, y - 15)
                self.line(x, y + 15, x, y + 40)
                self.poly([(x - 6, y - 15), (x + 6, y - 15), (x + 6, y + 15),
                           (x - 6, y + 15), (x - 6, y - 15)])
            elif k == "C":
                self.line(x, y - 40, x, y - 4)
                self.line(x, y + 4, x, y + 40)
                for dy in (-4, 4):
                    self.line(x - 12, y + dy, x + 12, y + dy)
            elif k == "L":
                self.line(x, y - 40, x, y - 15)
                self.line(x, y + 15, x, y + 40)
                self.symbols.append(f'<path class="sym" d="M {x} {y-15} ' +
                                    ' '.join(f"q 14 5 0 10" for _ in range(3)) + '"/>')
            else:
                self.line(x, y - 40, x, y - 14)
                self.line(x, y + 14, x, y + 40)
                if k in ("E", "G", "F", "H"):
                    self.poly([(x, y - 14), (x + 14, y), (x, y + 14), (x - 14, y), (x, y - 14)])
                    if k in ("E", "G"):
                        # Control inputs depicted as isolated labeled terminals,
                        # not electrically connected to the output diamond.
                        self.pin(d, "ctrl+", gx - 4, gy, "left")
                        self.pin(d, "ctrl-", gx + 4, gy, "right")
                        self.line(x - 40, y, x - 20, y)
                        self.line(x + 20, y, x + 40, y)
                        self.text(x - 23, y + 16, "+", "middle")
                        self.text(x + 23, y + 16, "−", "middle")
                else:
                    self.circle(x, y, 14)
                if k in ("V", "E", "H"):
                    self.line(x - 4, y - 6, x + 4, y - 6)
                    self.line(x, y - 10, x, y - 2)
                    self.line(x - 4, y + 6, x + 4, y + 6)
                else:
                    self.line(x, y - 8, x, y + 8)
                    self.poly([(x - 4, y + 3), (x, y + 8), (x + 4, y + 3)])
        self.symbols.append("</g>")


def _search(start, goals, blocked, w, h, limit):
    """A* with distance + bend penalty; no diagonal, crossing or shared track."""
    goal_list = tuple(goals)
    serial = count()
    def distance(p):
        return min(abs(p[0]-q[0]) + abs(p[1]-q[1]) for q in goal_list)
    state = (start, None)
    heap = [(distance(start), 0, next(serial), state)]
    cost, parent = {state: 0}, {}
    while heap:
        _, g, _, s = heappop(heap)
        if g != cost[s]:
            continue
        p, prev = s
        if p in goals:
            path = [p]
            while s in parent:
                s = parent[s]
                path.append(s[0])
            return path[::-1]
        for dr in DIRS:
            q = (p[0] + dr[0], p[1] + dr[1])
            if not (1 <= q[0] < w - 1 and 1 <= q[1] < h - 1):
                continue
            if q in blocked and q not in goals:
                continue
            nxt = (q, dr)
            ng = g + 1 + (1.5 if prev is not None and prev != dr else 0)
            if ng + distance(q) > limit or ng >= cost.get(nxt, float("inf")):
                continue
            cost[nxt], parent[nxt] = ng, s
            heappush(heap, (ng + distance(q), ng, next(serial), nxt))
    return None


def _components(points, edges):
    adj = defaultdict(set)
    for a, b in edges:
        adj[a].add(b)
        adj[b].add(a)
    remaining = set(points) | set(adj)
    islands = []
    while remaining:
        pending, seen = [min(remaining)], set()
        while pending:
            p = pending.pop()
            if p not in seen:
                seen.add(p)
                pending.extend(adj[p] - seen)
        islands.append(seen)
        remaining -= seen
    return islands


def route(drawing, named, *, max_distance=35, max_cost=45, prior=None):
    """Greedily connect nearby islands, leaving exact labels on all islands.

    Occupancy is reserved only after a successful route. The attempt budget
    bounds work on dense/high-fanout circuits; labels are always safe.
    """
    groups = defaultdict(list)
    for p in drawing.pins:
        groups[p.net].append(p)
    terminal_points = {p.point for p in drawing.pins}
    routed={net:set(edges) for net,edges in (prior or {}).items()}
    used={p for edges in routed.values() for e in edges for p in e}
    for n, ps in sorted(groups.items(), key=lambda item: (len(item[1]), item[0])):
        if n in named or len(ps) < 2 or len(ps) > 20:
            continue
        points = {p.point for p in ps}
        edges=set(routed.get(n,set()))
        own={p for edge in edges for p in edge}
        blocked = (drawing.blocked | terminal_points | used) - points - own
        islands = _components(points,edges)
        attempts = 0
        while len(islands) > 1 and attempts < 64:
            candidates = []
            for i, aa in enumerate(islands):
                for j in range(i + 1, len(islands)):
                    bb = islands[j]
                    dist, a, b = min((abs(a[0]-b[0])+abs(a[1]-b[1]), a, b) for a in aa for b in bb)
                    if dist <= max_distance:
                        candidates.append((dist, i, j, a, b))
            success = False
            for _, i, j, a, b in sorted(candidates):
                if attempts >= 64:
                    break
                attempts += 1
                aa, bb = islands[i], islands[j]
                other = set().union(*(v for k, v in enumerate(islands) if k != j))
                # Do not run through another island unless actually joining it.
                path = _search(a, bb, blocked | (other - {a}), drawing.w, drawing.h, max_cost)
                if path is None:
                    path = _search(b, aa, blocked | (set().union(*(v for k, v in enumerate(islands) if k != i)) - {b}),
                                   drawing.w, drawing.h, max_cost)
                if path is None:
                    continue
                edges.update(tuple(sorted((u, v))) for u, v in zip(path, path[1:]))
                aa.update(bb, path)
                islands.pop(j)
                success = True
                break
            if not success:
                break
        if edges:
            routed[n] = edges
            used.update(p for edge in edges for p in edge)
    return routed


def validate(drawing, routed):
    """Validate all islands against source pins, keepouts and one another."""
    owners, pin_owner = {}, {}
    pins = defaultdict(set)
    for p in drawing.pins:
        if p.point in pin_owner:
            raise ValueError("Two terminals share a coordinate")
        pin_owner[p.point] = p.net
        pins[p.net].add(p.point)
    for n, edges in routed.items():
        for a, b in edges:
            if abs(a[0]-b[0]) + abs(a[1]-b[1]) != 1:
                raise ValueError("Non-grid wire")
            for p in (a, b):
                if p in owners and owners[p] != n:
                    raise ValueError("Cross-net wire intersection")
                if p not in pins[n] and (p in drawing.blocked or p in pin_owner):
                    raise ValueError("Wire intersects keepout or foreign terminal")
                owners[p] = n
        for island in _components(pins[n], edges):
            if len(island) > 1 and len(island & pins[n]) < 2:
                raise ValueError("Routed island missing terminals")


def schematic(circ, nodes=None, tall=False):
    ds, warnings = devices(circ)
    if warnings:
        # Fail closed, rather than show an incomplete circuit as if it were valid.
        return '<p class="warn">电路图未生成：' + esc("；".join(warnings)) + '</p>'
    if not ds:
        return '<p class="c-note">没有可绘制器件。</p>'
    cols = min(2 if tall else 4, max(1, isqrt(len(ds)) + 1))
    outs = {net(n) for n in circ.get("outs", [])}
    def extent(n):
        return label_extent(("0 (GND)" if n == "0" else n) + (" (OUT)" if n in outs else ""))
    left = max([70] + [12 + label_extent(d.name) for d in ds] +
               [45 + extent(d.ports[p]) for d in ds for p in ("g", "ctrl+") if p in d.ports])
    right = max([70] + [13 + label_extent(d.detail) for d in ds] +
                [45 + extent(d.ports[p]) for d in ds for p in ("b", "ctrl-") if p in d.ports] +
                [5 + extent(n) for d in ds for n in d.ports.values()])
    lx = ceil(left / STEP) + 2
    dx, dy = lx + ceil(right / STEP) + 2, 14
    slots = placement(ds, cols)
    w = dx * (max(c for _, c, _ in slots) + 1)
    h = dy * (max(r for _, _, r in slots) + 1)
    d = Drawing(w, h, outs)
    for dev, c, r in slots:
        d.device(dev, c * dx + lx, r * dy + dy // 2)
    expected = {(dev.name, role): n for dev in ds for role, n in dev.ports.items()}
    actual = {(p.device, p.role): p.net for p in d.pins}
    if actual != expected or len(d.pins) != len(expected):
        raise ValueError("Schematic terminal mapping differs from netlist")
    # Supply and ground are intentionally named locally; use explicit supply
    # metadata when present, not voltage ranking or guessed node identity.
    named = {"0"} | {net(n) for n in circ.get("supply", [])}
    named |= {n for n in ("vdd", "vss", "vcc", "vee") if any(p.net == n for p in d.pins)}
    routed = route(d, named)
    validate(d, routed)
    wires, dots, labels_out = [], [], []
    pin_groups = defaultdict(set)
    for p in d.pins:
        pin_groups[p.net].add(p.point)
    labeled, connected = set(), set()
    for n, points in pin_groups.items():
        for island in _components(points, routed.get(n, set())):
            pp = island & points
            labeled.add((n, min(pp)))
            if len(pp) > 1:
                connected.update((n, p) for p in pp)
    for n, edges in sorted(routed.items()):
        degrees = defaultdict(int)
        for a, b in sorted(edges):
            degrees[a] += 1
            degrees[b] += 1
            wires.append(f'<line class="wire" data-net="{esc(n)}" x1="{a[0]*STEP}" y1="{a[1]*STEP}" x2="{b[0]*STEP}" y2="{b[1]*STEP}"/>')
        for (x, y), deg in sorted(degrees.items()):
            if deg >= 3 or (deg >= 2 and (x, y) in pin_groups[n]):
                dots.append(f'<circle class="dot" data-net="{esc(n)}" cx="{x*STEP}" cy="{y*STEP}" r="3"/>')
    for p in d.pins:
        x, y = p.point
        # All terminals are auditable, with exact D/G/S/B or A/B roles.
        attrs = (f'data-device="{esc(p.device)}" data-pin="{esc(p.role)}" data-net="{esc(p.net)}" '
                 f'data-x="{x*STEP}" data-y="{y*STEP}"')
        mode = "wired" if (p.net, p.point) in connected else "label"
        voltage = (nodes or {}).get(p.net)
        op = f" ({eng(voltage, 'V')})" if isinstance(voltage, (int, float)) else ""
        labels_out.append(f'<g {attrs} data-mode="{mode}"><title>{esc(p.device)}.{esc(p.role)} → {esc(p.net)}{esc(op)}</title>')
        if mode == "label":
            labels_out.append(f'<circle class="terminal" cx="{x*STEP}" cy="{y*STEP}" r="2.5"/>')
        if (p.net, p.point) in labeled:
            labels_out.append(d.port_labels[p])
        labels_out.append("</g>")
    name = "电路图"
    return (f'<svg class="chart sch" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w*STEP} {h*STEP}" '
            f'role="img" aria-label="{name}" style="min-width:{min(w*STEP, max(340, round(w*STEP*.8)))}px" '
            f'data-crossings="0" data-routed-nets="{len(routed)}">'
            f'<title>{name}</title>' + "".join(wires + d.symbols + dots + d.labels + labels_out) + "</svg>")
