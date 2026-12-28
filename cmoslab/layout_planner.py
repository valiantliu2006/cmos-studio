"""Conservative, netlist-driven schematic and physical-layout planning.

This is NOT a GDS generator or a DRC/LVS/PEX signoff engine. It never changes
connectivity, and it reports unsupported devices instead of silently dropping them.
Input: JSON with devices [{name,kind,pins:{role:net},...}] and optional ports.
"""
from __future__ import annotations
import json
import math
from collections import defaultdict
from html import escape
from pathlib import Path

POWER = {"vdd", "vcc", "vpwr", "avdd", "dvdd", "vdda"}
GROUND = {"0", "gnd", "vss", "vee", "agnd", "dgnd", "vssa"}
SUPPORTED = {"nmos", "pmos", "r", "c", "l", "v", "i", "diode", "subckt"}
GRID = 20


def _norm(value):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError("Every pin must reference a nonempty net string")
    return value  # Rail classification is not electrical aliasing.


def validate(spec):
    if not isinstance(spec, dict) or not isinstance(spec.get("devices"), list):
        raise ValueError("Expected object with devices list")
    names, devices = set(), []
    for d in spec["devices"]:
        if not isinstance(d, dict) or not isinstance(d.get("pins"), dict):
            raise ValueError("Each device needs a pins mapping")
        name = str(d.get("name", "")).strip()
        kind = str(d.get("kind", "")).lower()
        if not name or name in names or kind not in SUPPORTED:
            raise ValueError(f"Duplicate/empty name or unsupported device: {name} ({kind})")
        pins = {str(k): _norm(v) for k, v in d["pins"].items()}
        if not pins:
            raise ValueError(f"{name}: empty pins")
        if kind in {"nmos", "pmos"} and set(pins) != {"d", "g", "s", "b"}:
            raise ValueError(f"{name}: MOS must expose d/g/s/b explicitly")
        names.add(name)
        devices.append(dict(d, name=name, kind=kind, pins=pins))
    ports = spec.get("ports", {})
    if not isinstance(ports, dict):
        raise ValueError("ports must be a mapping")
    for side in ("inputs", "outputs", "power", "ground"):
        if not isinstance(ports.get(side, []), list):
            raise ValueError(f"ports.{side} must be a list")
    return devices, {k: [_norm(n) for n in ports.get(k, [])]
                     for k in ("inputs", "outputs", "power", "ground")}


def _classify(net, ports):
    if net in ports["power"]:
        return "power"
    if net in ports["ground"]:
        return "ground"
    if net in ports["inputs"]:
        return "inputs"
    if net in ports["outputs"]:
        return "outputs"
    if net.lower() in POWER:
        return "power"
    if net.lower() in GROUND:
        return "ground"
    return "internal"


def plan(spec):
    devices, ports = validate(spec)
    by_net = defaultdict(list)
    for d in devices:
        for role, net in d["pins"].items():
            by_net[net].append((d["name"], role))
    nets = sorted(by_net)
    # Connectivity-aware ordering: devices with common nets gravitate together.
    # Fixed seed ordering makes the output reproducible.
    ordered = sorted(devices, key=lambda d: (d["kind"] != "pmos", d["kind"] != "nmos", d["name"]))
    for _ in range(5):
        positions = {d["name"]: i for i, d in enumerate(ordered)}
        def bary(d):
            neighbors = [positions[name] for net in d["pins"].values()
                         for name, _ in by_net[net] if name != d["name"]]
            return sum(neighbors) / len(neighbors) if neighbors else positions[d["name"]]
        ordered.sort(key=lambda d: (round(bary(d), 5), d["name"]))
    # Physical rows: PMOS near upper rail; NMOS near lower rail.
    rows = {"pmos": [], "other": [], "nmos": []}
    for d in ordered:
        rows["pmos" if d["kind"] == "pmos" else "nmos" if d["kind"] == "nmos" else "other"].append(d)
    positions = {}
    for ridx, key in enumerate(("pmos", "other", "nmos")):
        for idx, d in enumerate(rows[key]):
            positions[d["name"]] = (240 + idx * 220, 180 + ridx * 260)
    width = max(720, 480 + 220 * max(map(len, rows.values()), default=0))
    height = 850
    # Each terminal gets an explicit net label. This is intentional electrical
    # connectivity, NOT an unconnected wire; no inter-net wire crossings exist.
    anchors = []
    for d in ordered:
        x, y = positions[d["name"]]
        roles = list(d["pins"])
        for i, (role, net) in enumerate(d["pins"].items()):
            side = "left" if i % 2 == 0 else "right"
            px = x - 78 if side == "left" else x + 78
            py = y - 36 + (i // 2) * 72
            anchors.append({"device": d["name"], "role": role, "net": net,
                            "x": px, "y": py, "side": side})
    # Ports are separate explicitly labeled terminals on boundary rails.
    port_items = []
    for net in nets:
        category = _classify(net, ports)
        if category == "internal":
            continue
        siblings = [p for p in port_items if p["side"] == category]
        idx = len(siblings)
        if category == "power":
            x, y = 120 + idx * 110, 55
        elif category == "ground":
            x, y = 120 + idx * 110, 785
        elif category == "inputs":
            x, y = 65, 150 + idx * 65
        else:
            x, y = width - 65, 150 + idx * 65
        port_items.append({"net": net, "side": category, "x": x, "y": y})
    warnings = []
    for net in nets:
        if len(by_net[net]) == 1 and _classify(net, ports) == "internal":
            warnings.append(f"Single-pin internal net: {net}; verify intended floating pin")
    # These are constraints/hints only; actual placement must be technology-aware.
    matched = defaultdict(list)
    for d in devices:
        if d.get("match_group"):
            matched[str(d["match_group"])].append(d["name"])
    layout_hints = {
        "matched_groups": dict(matched),
        "placement": ["PMOS above NMOS; keep differential pairs symmetric",
                      "Use common-centroid/interdigitation only after matching requirements are confirmed",
                      "Place critical analog nets short; separate noisy digital and sensitive analog nets",
                      "Place taps, guard rings, well ties and dummies per actual PDK rules"],
        "routing": ["Reserve upper/lower power rails; use wide power straps as PDK permits",
                    "Route inputs from left, outputs to right; minimize high-impedance parasitic capacitance",
                    "Avoid acute bends and same-layer shorts; use PDK-approved via arrays"],
        "signoff": ["Generate native schematic and layout with identical pin names and device connectivity",
                    "Run foundry DRC, extract connectivity and run LVS, then PEX and post-layout simulation",
                    "Reiterate on real error reports; never infer signoff from this planner"],
    }
    return {"devices": ordered, "positions": positions, "anchors": anchors,
            "ports": port_items, "nets": dict(by_net), "warnings": warnings,
            "layout_hints": layout_hints, "width": width, "height": height,
            "verification": {"schematic_net_labels": True, "cross_net_wire_crossings": 0,
                             "drc": "NOT_RUN", "lvs": "NOT_RUN", "pex": "NOT_RUN"}}


def svg(result):
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{result["width"]}" height="{result["height"]}" viewBox="0 0 {result["width"]} {result["height"]}">',
           '<rect width="100%" height="100%" fill="#fcfdff"/>',
           '<style>text{font:13px monospace;fill:#263547}.dev{fill:#f3f7fc;stroke:#334d6e;stroke-width:2}.pin{stroke:#607e9c;stroke-width:2}.port{fill:#116a8c}</style>',
           '<text x="30" y="25">Netlist-first drawing | same-net labels are electrically connected</text>']
    for d in result["devices"]:
        x, y = result["positions"][d["name"]]
        out.append(f'<rect class="dev" x="{x-48}" y="{y-50}" width="96" height="100" rx="9"/>')
        out.append(f'<text x="{x-39}" y="{y-12}">{escape(d["name"])}</text>')
        out.append(f'<text x="{x-39}" y="{y+12}">{escape(d["kind"].upper())}</text>')
    for p in result["anchors"]:
        x, y = p["x"], p["y"]
        cx, cy = result["positions"][p["device"]]
        tx = cx - 48 if p["side"] == "left" else cx + 48
        out.append(f'<path class="pin" d="M {tx} {y} H {x}"/>')
        off = -6 if p["side"] == "left" else 6
        anchor = "end" if p["side"] == "left" else "start"
        out.append(f'<text x="{x+off}" y="{y-6}" text-anchor="{anchor}">{escape(p["role"] + ":" + p["net"])}</text>')
    for p in result["ports"]:
        out.append(f'<circle class="port" cx="{p["x"]}" cy="{p["y"]}" r="5"/>')
        out.append(f'<text x="{p["x"]+9}" y="{p["y"]-7}">{escape(p["net"])}</text>')
    out.append('</svg>')
    return "\n".join(out)


def export(spec, destination):
    p = Path(destination).resolve()
    p.mkdir(parents=True, exist_ok=True)
    result = plan(spec)
    (p / "schematic.svg").write_text(svg(result), encoding="utf-8")
    (p / "layout_plan.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"svg": str(p / "schematic.svg"), "plan": str(p / "layout_plan.json"),
            "verification": result["verification"], "warnings": result["warnings"]}
