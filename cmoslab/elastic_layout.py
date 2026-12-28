"""Elastic stage geometry: a net is a segment with multiple attachment positions.

This module optimizes a schematic *plan*, not a PDK-specific physical layout.
Long feedback is rendered as matched IN/OUT net labels; actual metal routing
remains an explicit downstream obligation.
"""
from __future__ import annotations
from dataclasses import dataclass
from collections import defaultdict

@dataclass(frozen=True)
class NetSegment:
    net: str
    stage: str
    side: str
    x: int
    y0: int
    y1: int

    def attach(self, preferred_y: int) -> tuple[int, int]:
        return self.x, max(self.y0, min(self.y1, preferred_y))

def elastic_plan(spec: dict, iterations: int = 24, stage_gap: int = 240) -> dict:
    from .stage_planner import stage_plan
    from .layout_planner import validate, _norm
    if not 1 <= iterations <= 200:
        raise ValueError("iterations must be in 1..200")
    ds, ports = validate(spec)
    graph = stage_plan(spec)
    blocks = {str(b["id"]): b for b in spec["stages"]}
    # Preserve the stage's internal device ordering, but leave device geometry
    # as relative rows until cross-stage port placement has been optimized.
    stage_x = {}
    for col, group in enumerate(graph["columns"]):
        for idx, sid in enumerate(group):
            stage_x[sid] = 180 + col * stage_gap + idx * 85
    ys = {sid: float(180 + idx * 110) for group in graph["columns"]
          for idx, sid in enumerate(group)}
    base = dict(ys)
    inputs = defaultdict(list)
    outputs = defaultdict(list)
    for sid, b in blocks.items():
        for net in b.get("inputs", []):
            inputs[_norm(net)].append(sid)
        for net in b.get("outputs", []):
            outputs[_norm(net)].append(sid)
    links = []
    for net, producers in outputs.items():
        for a in producers:
            for b in inputs.get(net, []):
                if a != b:
                    links.append((a, b, net))
    # Treat long returns as named interfaces; they do not constrain a stage's
    # vertical position to chase a long backward wire.
    adjacent, labeled = [], []
    for a, b, net in links:
        if abs(graph["stage_columns"][a] - graph["stage_columns"][b]) <= 1:
            adjacent.append((a, b, net))
        else:
            labeled.append((a, b, net))
    # Jacobi updates avoid order dependence. The anchor term prevents
    # unbounded drift; movement is clamped to the design's vertical canvas.
    for _ in range(iterations):
        targets = defaultdict(list)
        for a, b, _ in adjacent:
            targets[a].append(ys[b])
            targets[b].append(ys[a])
        next_y = {}
        for sid in sorted(ys):
            neighbors = targets[sid]
            desired = (sum(neighbors) + 0.8 * base[sid]) / (len(neighbors) + 0.8)
            next_y[sid] = max(120.0, min(800.0, 0.55 * ys[sid] + 0.45 * desired))
        ys = next_y
    segments = []
    for sid in sorted(blocks):
        x = stage_x[sid]
        y = round(ys[sid])
        for side, nets in (("in", blocks[sid].get("inputs", [])),
                           ("out", blocks[sid].get("outputs", []))):
            for idx, net in enumerate(dict.fromkeys(map(_norm, nets))):
                # Segment spans a finite interval, so attachments can move.
                cy = y + (idx - (len(nets)-1)/2) * 44
                segments.append(NetSegment(net, sid, side,
                                           x - 85 if side == "in" else x + 85,
                                           round(cy - 16), round(cy + 16)))
    lookup = {(s.stage, s.side, s.net): s for s in segments}
    connections = []
    for a, b, net in adjacent:
        start = lookup[(a, "out", net)]
        end = lookup[(b, "in", net)]
        mid = round((start.y0 + start.y1 + end.y0 + end.y1)/4)
        p = start.attach(mid)
        q = end.attach(mid)
        # Cross-stage route via horizontal track; geometry is not accepted
        # as crossing-free until a separate obstacle/segment checker runs.
        connections.append({"net": net, "from": a, "to": b,
                            "polyline": [list(p), [p[0]+20, p[1]],
                                         [p[0]+20, q[1]], list(q)],
                            "status": "UNVERIFIED_GEOMETRY"})
    for a, b, net in labeled:
        connections.append({"net": net, "from": a, "to": b,
                            "label_pair": [f"{net}:OUT", f"{net}:IN"],
                            "status": "LOGICAL_LABEL_ONLY"})
    return {"stage_centers": {sid: [stage_x[sid], round(y)] for sid, y in sorted(ys.items())},
            "net_segments": [vars(s) for s in segments],
            "connections": connections,
            "stage_order": graph["columns"],
            "memory": {"stage_centers": {sid: [stage_x[sid], round(y)] for sid, y in ys.items()},
                       "net_lanes": graph["net_lanes"]},
            "verification": {"net_names_preserved": True,
                             "geometric_crossings": "NOT_CHECKED",
                             "physical_routing": "NOT_DONE",
                             "drc": "NOT_RUN", "lvs": "NOT_RUN", "pex": "NOT_RUN"}}
