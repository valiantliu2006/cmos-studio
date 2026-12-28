# Stage geometry candidate — offline validation

This branch adds a common Python engine behind the **existing**
`cmos_layout_plan` MCP entry point when a verified `stages` array is
provided. It exports the actual generated `schematic.svg`, `baseline.svg`,
`layout_plan.json` and `review.html` (interactive before/after and zoom,
without a second JS layout algorithm). The unreleased old `viewer/index.html` was an
exploratory simulation only, not the acceptance output.

The planner uses exact net identity. A net classified as a power/ground rail
is **not renamed or electrically aliased**. Multiple VSS/VEE/AGND nets
remain distinct unless the original netlist explicitly connects them.
Topology is fixed; dimensions, values and device model parameters do not
drive layout placement.

* Group devices in explicit signal stages. Order forward paths left to
  right, expanding feedback SCCs into individual stage columns rather
  than stacking all their members at one coordinate.
* First place devices inside disjoint stage tiles, with complementary
  MOS pairs vertically arranged. Adjust each device's height independently
  within its tile to reduce the signal terminal alignment cost. Placement
  retains device identities; never swaps D/G/S/B.
* Connect nearby pins using orthogonal A* on a unit grid. Same-net islands
  are reusable wire segments; the router attaches to available points
  along a connected island. Occupied foreign nets, terminals, device
  bodies and label keepouts are forbidden. Sparse/long or blocked routes
  use exact same-name schematic labels, not fictitious metal.
* Independently audit source pins, exact net labels, actual SVG grid
  segments, cross-net contacts and conservative visible text bounding
  boxes. Reject topology mismatch or unsupported devices, rather than
  silently omitting or substituting a device.
* Name each boundary port explicitly. Positive rails above, ground rails
  below, signal inputs on left, outputs on right. Stage labels are
  explanatory, not an electrical net alias.

## Usage

From the repository root:

```bash
python -m cmoslab.stage_render viewer/fixtures/exp1_common_source.json --out out/exp1_preview
python -m unittest discover -s tests -p 'test_stage_*.py' -v
```

Open `out/exp1_preview/review.html` in Chrome/Edge. For users of ZCode,
call `cmos_layout_plan` with the **verified** JSON netlist plus explicit
stages and an output name; open the returned `review` file. Do not infer
a netlist from a screenshot. The original program still supports no-stage
input as a legacy abstract all-label diagram.

Reference fixtures are independently authored standard circuits:
four basic amplifiers (CS, CG, SF, cascode), the existing eight-MOS
two-stage reference, a block-level divider, a 24-transistor clock buffer
and master/slave latch/divider topology, and scalable inverter/feedback
chains. They do not represent the actual original native Cadence deck or
PDK, and there is no claimed transistor sizing/simulation performance.
Long or dense connections may be split into labeled islands.

## Acceptance boundary

A verified schematic is **not** a layout. No transistor diffusion,
well/tap/PCell geometry, vias, layer routing or process spacing is
generated. DRC, LVS, PEX and post-layout simulation are NOT_RUN.
Physical layout needs an explicit approved technology and pin geometry,
native source and extracted view comparison. Do not merge solely on
abstract tests or claim signoff. Keep the feature branch until the
geometry quality gate and physical planning gate are assessed separately.

Legacy plugin baseline had four failing tests in `test_virtuoso_gui.py`
before these changes (fixed interpreter in .mcp.json, stale-frame and
expiry guards, guest-shell window guard). These are unrelated to the
stage renderer but must be investigated before the next full release.

### Split-sheet inspection

Supply an optional `display_groups` map: group title -> list of actual stage
IDs. The groups must cover every stage exactly once. The engine computes
cross-group boundary nets from the original device incidences and explicit
stage directions. The resulting sheets have true source pin names, power
and ground identities, and no new electrical hierarchy. The full diagram
remains unchanged. The inspection report links to each generated sheet.

The local vertical optimizer is accepted only when the actual routed
candidate is no worse than its baseline in the lexicographic order:
(1) feasible hard geometry; (2) labeled island count; (3) number of
wired terminals; (4) wire length; (5) alignment cost. The preview JSON
records the rejected candidate too. Standard MOS and resistor series paths
with unambiguous source/drain or resistor terminal relationships are stacked
vertically; branching cases are not forced into artificial stacks.
Heuristic electrical findings are preserved separately without rewriting
the source terminals.
