# Physical preview r2 (experimental; not a foundry layout)

This independent stage converts **supplied master geometry** into actual
Manhattan metal rectangles and explicit vias. It does NOT create transistors,
wells, contacts, guard rings, dummy structures, power sizing, or native
Virtuoso layout cells. The synthetic fixture is invented for testing, not
SMIC or any other foundry technology. It must never be used as a process deck.

## Contract

`cmos_physical_plan_preview` is a separate, opt-in MCP preview tool in this
feature branch. It accepts:

- `spec`: exact devices, terminal roles and named nets, with external ports.
  Any supplied device attributes must match the chosen master metadata.
- `technology`: explicit name, scope (`synthetic` / `user_technology`),
  DBU per micron, grid pitch, routing layers (even integer width, spacing,
  preferred direction), via rules (two metal layers, cut layer, cut size,
  cut spacing and per-metal enclosure), and explicit legal masters.
- Each master: device kind, explicit parameter mapping, local bbox, allowed
  orientation (R0/R180/MX/MY currently), exact local pin rectangles and grid
  access centers, explicit layer-specific obstruction rectangles.
- `placement`: exact source instance -> master, orientation and DBU x/y.
  This revision does not claim to choose technology-correct device dimensions.
- `ports`: exact boundary role, net, layer, rectangle and access point;
  `bounds`: explicit integer-DBU routing boundary.
- `output_name`: safe basename. Writes only JSON, SVG and a self-contained layer/net inspection HTML in a new preview
  directory. Missing rules, incomplete terminal maps, inconsistent geometry,
  impossible topology or search exhaustion reject; never emits a partial
  plan as successful. Does not touch the VM or an existing preview directory.

The program reserves pin/obstruction/metal shapes, then routes each net to
its existing connected grid tree. It tries two bounded routing orders,
merges collinear same-net wire intervals, and chooses only among candidates
that pass independent rectangle/metal/via audit. Objective is wire length +
4*pitch*via count (tie: segment count); this is a geometric surrogate, not a
performance, resistance or capacitance metric. Cross-layer crossing is not
electrical contact. A via contains a cut and two enclosing landing rectangles.
The independent audit extracts components from touching metal polygons and
explicit via bridges, rejects cross-net contacts and simplified spacing,
opens, or orphan conductors, and matches serialized source identity.
No same-name label shortcut is used.

Prototype limitations: rectangle and conservative Chebyshev spacing only,
no via arrays/current rules, density/antenna/EM, enclosure outside declared
via landing, actual device extraction or well/tap checks. Master geometry,
native model bindings and technology declarations are trusted caller inputs;
even `user_technology` remains an unverified abstract plan. A true PDK and
native extraction/DRC/LVS/PEX are necessary for physical signoff.
The model must not infer a legal master from a guessed generic device size.

## Reproduction and gate

```sh
python -m unittest discover -s tests -p 'test_physical*.py' -v
python -m unittest discover -s tests -v
node tests/preflight_smoke.cjs
```

Synthetic fixture master rectangles and layout are in
`tests/physical_fixtures.py`, and course reference source maps in
`tests/stage_fixtures.py` and `viewer/fixtures`. These are not the user's
original Spectre-exported layouts. The same stdio MCP tool is tested for
successful preview, rejection of missing tech, unsafe output names and
existing destinations. A serialized JSON roundtrip must re-audit exactly.
Full native checks and GUI interpreter configuration in ZCode still need
an authorized environment; do not merge the physical module as signoff.

Next: automatically place legal master variants stage-by-stage from their
actual bbox/pin geometry, reserve real top/bottom rail trunks with exact net
identity, move individual devices and measure route quality jointly,
and render each layer separately. Investigate EXP3 alternate order failing
on CORE_VDD. Then implement native dry-run manifest and independent export
comparison before any actual working-copy write.
