"""Stage-first connectivity planner with persistent routing reservations.

Schematic placement metadata only; never asserts DRC/LVS/PEX success.
"""
from collections import defaultdict
from dataclasses import dataclass, field


@dataclass
class RouteMemory:
    stage_order: list = field(default_factory=list)
    net_lanes: dict = field(default_factory=dict)
    reservations: dict = field(default_factory=dict)
    feedback: list = field(default_factory=list)

    def reserve(self, net, stage, lane):
        key = (stage, lane)
        if key in self.reservations and self.reservations[key] != net:
            raise ValueError(f"occupied channel {key}: {self.reservations[key]}")
        self.reservations[key] = net


def _scc(graph):
    """Tarjan SCC: feedback loops become atomic placement blocks."""
    index, stack, active, indices, low, groups = 0, [], set(), {}, {}, []
    def visit(v):
        nonlocal index
        indices[v] = low[v] = index
        index += 1
        stack.append(v)
        active.add(v)
        for w in sorted(graph[v]):
            if w not in indices:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in active:
                low[v] = min(low[v], indices[w])
        if low[v] == indices[v]:
            group = []
            while True:
                w = stack.pop()
                active.remove(w)
                group.append(w)
                if w == v:
                    break
            groups.append(sorted(group))
    for v in sorted(graph):
        if v not in indices:
            visit(v)
    return groups


def stage_plan(spec, prior=None):
    """Return stage columns, port ordering, and conflict-free named-net lanes.

    Requires explicit stage blocks. Internal power/ground pins are not signal edges.
    A net connecting a producer to a consumer defines a directed edge.
    Feedback SCCs are grouped and flagged for dedicated return channels.
    """
    from .layout_planner import validate, _classify, _norm
    devices, ports = validate(spec)
    blocks = spec.get("stages")
    if not isinstance(blocks, list) or not blocks:
        raise ValueError("stages must be a nonempty list of {id,devices,inputs,outputs}")
    device_names = {d["name"] for d in devices}
    owner, stage_ids, produced, consumed = {}, set(), defaultdict(set), defaultdict(set)
    for block in blocks:
        sid = str(block.get("id", ""))
        if not sid or sid in stage_ids:
            raise ValueError("stage IDs must be unique and nonempty")
        stage_ids.add(sid)
        for name in block.get("devices", []):
            if name not in device_names or name in owner:
                raise ValueError(f"unknown or multiply owned device {name}")
            owner[name] = sid
        for net in block.get("inputs", []):
            consumed[_norm(net)].add(sid)
        for net in block.get("outputs", []):
            produced[_norm(net)].add(sid)
    if set(owner) != device_names:
        raise ValueError(f"unassigned devices: {sorted(device_names-set(owner))}")
    # Reject stage declarations that contradict the actual device pin netlist.
    nets_by_stage = defaultdict(set)
    for d in devices:
        nets_by_stage[owner[d["name"]]].update(d["pins"].values())
    for block in blocks:
        sid = str(block["id"])
        for n in list(block.get("inputs", [])) + list(block.get("outputs", [])):
            if _norm(n) not in nets_by_stage[sid]:
                raise ValueError(f"stage {sid} declares disconnected port {n}")
    graph = {s: set() for s in stage_ids}
    for net, sources in produced.items():
        if _classify(net, ports) in ("power", "ground"):
            continue
        if len(sources) > 1:
            raise ValueError(f"ambiguous multiple stage drivers for {net}: {sorted(sources)}")
        for source in sources:
            for dest in consumed.get(net, ()):
                if dest != source:
                    graph[source].add(dest)
    groups = _scc(graph)
    group_of = {sid: i for i, group in enumerate(groups) for sid in group}
    dag = {i: set() for i in range(len(groups))}
    indegree = {i: 0 for i in dag}
    for a, ends in graph.items():
        for b in ends:
            i, j = group_of[a], group_of[b]
            if i != j and j not in dag[i]:
                dag[i].add(j)
                indegree[j] += 1
    ready = sorted(i for i, n in indegree.items() if n == 0)
    columns = []
    while ready:
        i = ready.pop(0)
        columns.append(groups[i])
        for j in sorted(dag[i]):
            indegree[j] -= 1
            if indegree[j] == 0:
                ready.append(j)
                ready.sort()
    stage_col = {sid: i for i, group in enumerate(columns) for sid in group}
    feedback = sorted([group for group in groups if len(group) > 1] +
                      [[sid] for sid in stage_ids if sid in graph[sid]])
    # Nets span columns; interval coloring reserves a separate track for
    # simultaneously active, electrically different nets.
    intervals = []
    for net in sorted(set(produced) | set(consumed)):
        if _classify(net, ports) in ("power", "ground"):
            continue
        columns_for_net = [stage_col[s] for s in produced[net] | consumed[net]]
        if not columns_for_net:
            continue
        intervals.append((min(columns_for_net), max(columns_for_net), net))
    intervals.sort()
    memory = RouteMemory(stage_order=columns, feedback=feedback)
    prior_lanes = (prior or {}).get("net_lanes", {})
    for start, end, net in intervals:
        # Previous lanes are preferences, never permission to overlap.
        candidates = ([prior_lanes[net]] if net in prior_lanes else []) + list(range(len(intervals) + 1))
        for lane in dict.fromkeys(candidates):
            if all((col, lane) not in memory.reservations for col in range(start, end + 1)):
                for col in range(start, end + 1):
                    memory.reserve(net, col, lane)
                memory.net_lanes[net] = lane
                break
    # Stable top-to-bottom ordering; explicit ports override alphabetical sort.
    order = {n: i for i, n in enumerate(ports["inputs"] + ports["outputs"])}
    net_order = sorted(memory.net_lanes, key=lambda n: (memory.net_lanes[n], order.get(n, 10**9), n))
    return {
        "columns": columns,
        "stage_columns": stage_col,
        "net_lanes": memory.net_lanes,
        "net_order": net_order,
        "reservations": [{"stage": col, "lane": lane, "net": net}
                         for (col, lane), net in sorted(memory.reservations.items())],
        "feedback_groups": feedback,
        "interstage_edges": [{"from": a, "to": b} for a in sorted(graph) for b in sorted(graph[a])],
        "verification": {"net_intervals_conflict_free": True, "drc": "NOT_RUN",
                         "lvs": "NOT_RUN", "pex": "NOT_RUN"},
        "limitations": ["Stage IO directions must be supplied from a verified topology",
                        "SCC feedback needs dedicated physical return routing",
                        "Track allocation is not geometric wire routing",
                        "Same-net label connectivity is not native Cadence connectivity"],
    }
