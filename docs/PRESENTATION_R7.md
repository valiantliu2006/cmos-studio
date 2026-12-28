# R7: compact schematic presentation (read-only)

R7 improves the existing logical-grid preview. It never writes native
Virtuoso OA cells, and is not a PDK/DRC/LVS/PEX checker.

- For recognized complete small-circuit role/net signatures, choose a
  topology-specific schematic arrangement: resistor-biased CS/CG/SF and
  cascode, two-stage Miller differential pair, op-amp feedback/open-loop
  benches, two-TG/two-inverter latches, RF-biased divider bench. Match actual
  terminal names and net equalities, not instance names or numeric values.
  Unrecognized cases keep deterministic generic stage placement.
- Distinct supply names remain distinct. Connect explicit boundary pins to
  actual same-net terminals or wire components. A rail segment is an audited
  electrical wire, not decorative metal or an invented net/pin. Try small
  rail-first and boundary-first route orders with exact same-net island
  merging, not blindly increasing wire length. Every island still has its
  exact net name. A local same-name label is legitimate in a schematic;
  isolated boundary/rail labels are measured separately.
- A compact candidate jointly assigns input/output label rows, preserves
  exact source instance/terminal mapping, rejects visible text overlap,
  cross-net wires and keepouts. It may fall back to the previous candidate.
  Actual connected boundary, connected rail, terminal coverage, logical
  islands, canvas area and wire length are available in plan metrics.
- Conventional *complete* subcircuit port signatures give presentation-side
  hints (e.g. VINP/VINN left, VOUT right, VDD top). This does not infer a
  native CDF pin direction or change port identity. Horizontal passive
  symbols in recognized templates retain their exact A/B mapping.
- Long names, large circuits, and unrecognized topologies use the existing
  bounded general planner. Full-transistor display of a hierarchy must be
  grounded in an explicit source expansion: never synthesize missing
  masters or infer unresolved parameters. All parameter values stay source
  data, not placement constraints.

The metrics concern logical display only. A more connected drawing can
have longer total wire length; do not infer physical capacitance or area.
Check actual source/netlist and native Ctrl-side placement separately.

## Measured verification (2026-12-28)

On 13 complete reconstructed course-reference circuits using identical
inputs (not native exports), the final R7 candidate produced:

| metric (logical SVG) | R6 | R7 |
|---|---:|---:|
| canvas area, summed px² | 16,564,300 | 7,294,900 |
| wired source terminals | 169 | 210 |
| logical net islands | 189 | 130 |
| actually wired boundary ports (out of 61) | 29 | 61 |
| actually wired rail boundary ports (out of 25) | 0 | 25 |
| total logical wire length px | 39,680 | 46,450 |

On all 20 original reference and display-cut views: area 20,122,800 →
9,079,100 px², wired boundary 48 → 94/95, wired rails 0 → 39/39.
All 20 were re-exported through the production layout entrypoint; selected
coordinates and segments matched the independent preview, and separately
parsed SVGs passed exact terminal map/geometry/label/island audits.
The isolated clock endpoint in a one-block divider cut remains connected
by an exact-name label, not a real wire. Large full-flattened divider
figures are better treated as debug views, alongside the simpler cuts.

Full final development suite 113/113; stable-preview selection suite
80/80 (including packaged stdio launch). These are offline implementation
tests, **not** real Virtuoso operations. User course-reference materials
are private and not embedded in this repository.
