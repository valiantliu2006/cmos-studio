# Virtuoso Layout Planner (experimental)

This is an additive extension to CMOS Studio, not a replacement for its existing schematic renderer or Cadence bridge.

## Usage
From the repository root:

```python
from cmoslab.layout_planner import export
spec = {
 "devices": [
  {"name":"MP1","kind":"pmos","pins":{"d":"out","g":"in","s":"vdd","b":"vdd"}},
  {"name":"MN1","kind":"nmos","pins":{"d":"out","g":"in","s":"0","b":"0"}}
 ],
 "ports":{"inputs":["in"],"outputs":["out"],"power":["vdd"],"ground":["0"]}
}
print(export(spec, "out/layout_plan"))
```

The SVG is a **logical, label-connected schematic visualization**. Every pin carries an explicit net name; labels with the same name mean the same electrical net. No unrelated nets are drawn across each other. The placement plan is a preliminary floorplan suggestion, **not** a native Cadence schematic, layout, SKILL script, or manufacturable GDS.

## Rules
- VDD/positive supplies top; ground/negative supplies bottom.
- Inputs left; outputs right.
- PMOS rows above NMOS; nearby components grouped by shared nets.
- Preserve source/drain/bulk pin identities and explicit instance names.
- No speculative device merges, pin swaps, or silent netlist changes.
- Matched devices: specify `match_group`; the plan records groups for later common-centroid design.
- Physical routing, well ties, guard rings, dummies, metal widths, spacing, via arrays, density and antenna checks require the actual PDK.

## Virtuoso verification gate
1. Obtain a verified PDK, technology file, device master/CDF mappings, pin map, units, and cellview names.
2. Create native schematic/layout via approved Cadence APIs in a **staging library**, not by mouse-clicking blindly.
3. Compare the exported connectivity against the source netlist; do not rely on the SVG as a netlist.
4. Run foundry DRC; resolve violations and retain the rule deck/log.
5. Run LVS with matching device parameters and pin labels; resolve opens, shorts, and parameter mismatches.
6. Run PEX and post-layout Spectre; compare target performance, iterate placement/routing.
7. Only report PASS when the corresponding external tool logs confirm it.

## ZCode
Existing `cmos-studio` marketplace remains intact. For an agent, read this guide, transform the **verified** netlist into the JSON schema, invoke `export` in the same Python environment, inspect the SVG and JSON, then use existing Virtuoso GUI tools for human-supervised review. This branch does not yet register a new MCP tool or perform Cadence writes; integration needs the actual Virtuoso PDK and environment for safety.
