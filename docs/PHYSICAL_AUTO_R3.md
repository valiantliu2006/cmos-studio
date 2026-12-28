# Stage-first automatic physical preview r3

**Experimental abstract metal geometry, not a native PDK layout.** This
iteration removes the need to hand-place every device in the preview.
The caller must still provide verified master geometry and selected variant
per device; the program cannot infer the original W/L, foundry models,
PCell or legal geometry without an authorized technology export.

## Input and result

The new stdio tool `cmos_auto_physical_preview` consumes the same exact
device/pin/port/stage netlist and explicit technology schema as
[physical preview r2](PHYSICAL_PREVIEW_R2.md). In addition:

- `master_choices`: one entry per original instance, supplying
  `{"master":"exact_master_name","orientations":["R0","MY"]}`. The
  allowed orientations must be explicitly legal in the supplied master.
  Exact input attributes must match the master's parameter map. The
  master bbox must include caller-defined placement keepouts.
- `port_layers`: an explicit routing layer for every nonempty side
  (inputs, outputs, power, ground). Port width uses the supplied layer
  width. Width/spacing and direction are not invented.
- `candidate_budget`: 1 to 5; chooses a bounded number of unique geometry
  candidates (duplicates need not be routed). Default 5.
- `output_name`: new safe directory basename, refuses existing names.

It outputs the placed device/master/parameter identities, exact port
rectangles, declared physical power/ground trunks, routed wires/vias,
geometry extraction receipt, candidate measurements, SVG and an
interactive layer/net review HTML. The JSON includes original inputs so
`audit_auto` can independently verify the serialized result.

## Algorithm

1. Validate exact netlist and stage ports, reject undeclared cross-stage
   connections and ambiguous signals. Use the dependency order; keep
   original declared order within cyclic feedback groups instead of
   collapsing them into a single physical stage.
2. Choose only explicitly legal orientations. Port-affinity candidate
   uses actual transformed master access coordinates, not device names.
   Place PMOS above NMOS, stack columns or pack rows two devices wide.
   Same-source/body same-type MOS pairs with differing gates are aligned
   side by side as a geometric hint, not a matching guarantee.
3. Reserve distinct actual horizontal top/bottom supply tracks on the
   caller's chosen layers, connecting exact supply port access points.
   Every grid point on each trunk becomes a routable same-metal tap.
   Different supply nets remain separate even if both are grounds.
   Route all remaining source-pin nets using the r2 multilayer router.
4. Try four tiered candidate placement geometries, then one bounded
   one-device grid-height movement suggested by incident signal span.
   Pair alignment is not broken by the local candidate. Each candidate
   may fail; no partial/failed plan is selected. Only successful real
   metal routes with independent rectangle/via connectivity & spacing
   audit enter selection. This is not a proxy-only geometry score.
5. Minimize length(DBU) + 4*pitch*via_count + bounding_canvas_area/(16*pitch);
   tie by number of wire segments then stable candidate name. The last
   term is a declared packing surrogate, not a process metric.

Actual rail presence is independently verified by continuous metal
centerline coverage; the declared rail does not count as metal by
itself. The audit verifies the original instance-to-master mapping,
orientation permissions, all stage columns, allowed port layer and
side, full-width rail identity and separate track height, and the same
r2 DSU polygon/via extraction. Deleting a rail wire is detected.

## Verification and limitations

```sh
python scripts/benchmark_physical_auto.py --out /tmp/physical-auto-reference
python -m unittest discover -s tests -p 'test_physical_auto.py' -v
python -m unittest discover -s tests -v
```

The fixtures combine independently authored reference topologies and
synthetic technology, never user native exports. See
[actual measurements](PHYSICAL_AUTO_MEASUREMENTS_20261228.md).
This is not common-centroid placement, extracted matching, tap/well/guard
ring generation, current/EM rail sizing, antenna or density compliance.
Supply tracks use the caller's layer width, which may be inadequate for
the real circuit's currents. Actual licensed Virtuoso/PDK export,
non-destructive working-copy construction, LVS/DRC/PEX and post-layout
simulation have not run and are not implied by this receipt.

Next: improve original schematic real wire/label clarity with stage,
branch and feedback stress tests; build a deterministic dry-run native
manifest for placement and ports with actual technology bindings when
available. Do not treat this preview as ready to overwrite original
cells or fabricate.
