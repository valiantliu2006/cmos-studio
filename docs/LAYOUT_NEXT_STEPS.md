# Layout integration gate

Status: isolated prototype branch. The old numerical engine and native
Cadence GUI entry points remain in main. Do not deploy the new geometry
as a fabrication/layout engine.

## Next iterations

1. Compare rendered reference cases (full and split): prioritize compact
   series stacks, differential symmetry, short local feedback and real
   rails vs purely decorative labels. Quantify island count, total wire
   length, and label collisions. Test branched and adversarial edge cases,
   large circuits and shuffled instance names, not only three fixtures.
2. A distinct physical planning module must accept explicit technology
   abstractions: legal PCell/master names, units and orientation,
   device bounding boxes, real accessible pin rectangles/layers,
   grid, width/spacing, via/contact enclosure, blocked polygons.
   **No guessed SMIC geometry or generic model presented as actual PDK.**
   Build a tested multilayer router from those supplied abstractions,
   with physical connectivity checks from touching polygons/vias,
   no same-name-label shortcut. Only an actual native PDK can establish
   DRC/LVS/PEX success. Use authored synthetic layer rules for engineering
   feasibility tests; separate results from target-PDK acceptance.
3. Prepare a staged non-destructive Virtuoso adapter with explicit
   master/pin mapping and a dry-run manifest; never overwrite the original
   waveform-producing cell. When native data is available, export the
   staged schematic/layout, compare exact device terminal/parameter map,
   independently run actual DRC/LVS/PEX and post-layout checks.
4. Integration: repeat full plugin unit suite and real MCP stdio smoke.
   Investigate the four pre-existing failures; don't hide them by deleting
   checks. If the intended ZCode version needs local interpreter override,
   preserve an explicit user-configured path and test both forms. Use
   a separate staging feature and only merge once the agreed scope and
   meaningful native/offline verification gates pass. Version and marketplace
   metadata must agree; never publish a physical-layout capability claim
   for a schematic-only result.

The experimental work must not compete with CAI training or consume paid
resources. Routine validation should update the development branch and
private progress report. No actual Cadence installation/authorization
is assumed in the cloud.


## 2026-12-28 r2 checkpoint

The explicit-tech metal router and independent polygon connectivity/spacing
audit now exist in `cmoslab/physical_plan.py`. Read
[physical preview contract](PHYSICAL_PREVIEW_R2.md) and
[actual measurements](PHYSICAL_PREVIEW_MEASUREMENTS_20261228.md).
Ten synthetic circuits, including the full Exp3 transistor-level reference,
have actual routed metal with independent no-open/no-cross-net checks.
This is not a native physical layout: actual master placement is still
provided by caller, the fixture geometry is invented, and EXP3 has a failed
alternative routing order. Next optimize stage-based legal-master placement,
real rail trunks and analog symmetry; use layer/net filter review HTML to
inspect the same solver output. The four pre-existing offline GUI failures
are now addressed: strict 90s one-use frame token, exact screenshot digest,
foreground window confirmation, and restored configurable interpreter.
Actual ZCode interpolation/VM remains unverified, and original 0.6.1
package instructions remain available. Keep main and marketplace versions
unchanged until actual integration scope/gate is satisfied.

## 2026-12-28 r3 checkpoint

Automatic stage-first placement is implemented separately in
`cmoslab/physical_place.py` and exposed by the experimental stdio MCP tool
`cmos_auto_physical_preview`. The caller supplies only exact master variant,
legal orientation list and explicit port layers, not coordinates. Each stage
uses actual transformed bboxes; supplies get distinct actual full-width
tracks outside the device band, and candidate routing is independently
audited before cost selection. See [contract](PHYSICAL_AUTO_R3.md) and
[measured results](PHYSICAL_AUTO_MEASUREMENTS_20261228.md). For Exp3 the
actual same-rail baseline objective improved 12.3%, bounding area 35.4%
smaller; 63 vias, 218 segments and 102 source terminals/ports audited. No
actual PDK or signoff is implied. Existing explicit-placement tool retains
backward-compatible no-trunk behavior.

Next priority: original schematic drawing (thin real wires, same-net island
reduction, short feedback, long-name branching, input/ground pin readability)
and a deterministic native dry-run cell manifest using actual source terminal
identity and the already-supplied technology masters. Inspect actual exported
SVG before any release. A native Virtuoso work-copy operation remains gated
on actual export/PDK and target host, not by synthetic results. Stable
schematic preview integration may be evaluated separately from experimental
physical features; no changes to main or release version yet.

## 2026-12-28 r4 checkpoint

The schematic renderer now reduces same-net islands through compact stage
tiles, left-to-right input coupling capacitors (rail shunt capacitors remain vertical), input/output port height
alignment, and *stage-local* rail/high fanout routing after ordinary signal
nets. Every joined island consumes actual reserved unit wire segments; no
cross-net shortcuts, global rail aliases or unlabeled islands. A two-stage
feedback example connects by real wires; long feedback retains exact-name
cuts. Exact node "0" is displayed as "0", not an alias. The final export still
selects only independently validated geometry; its baseline remains the
unoptimized renderer. Local named rail islands are not physical metal rails.

A read-only native-source staging contract is now available through
`cmos_native_schematic_dry_run`; see [contract](NATIVE_SCHEMATIC_DRY_RUN_R4.md).
It freezes a complete caller-supplied export, retains exact native master,
terminal and parameter identity, and refuses original-target/ambiguous input.
It does not execute SKILL, create work copies or claim live source or target
validation. Next: selective schematic-only release candidate, independent
package installation/MCP verification in the built marketplace, UI discovery
and manual native work-copy adapter against a real source export. Continue to
keep experimental physical router out of the release until appropriate scope
and real PDK evidence are established.

## r5 native source capture (read-only, real host test pending)

Added native/cmoslab_capture_ro.il and cmoslab/native_capture.py:
read-only OA acquisition contract, literal parser, exact per-master mapping,
independent orthogonal DBU bbox transform verification and source/target
captured identity comparison. Native execution is NOT_RUN. The VMware helper
only prepares a fresh 700 guest directory and copies the static script; the
user consciously runs one CIW expression, then collects one fixed-name file.
No shell cleanup, VM startup, GUI action, native mutation or arbitrary
guest reads. See [Chinese procedure](NATIVE_CAPTURE_R5_CN.md). The standalone
pack does not install or replace 0.7.0. Source must be the original
waveform-producing cellview; no source file was accessible locally.
Only supported scalar explicit connectivity is compiled. Inherited,
hierarchical/switch, PCell callback and actual Spectre behavior remain
unverified. Obtain actual capture before claiming native availability;
do not merge this experiment into main until real host verification.
