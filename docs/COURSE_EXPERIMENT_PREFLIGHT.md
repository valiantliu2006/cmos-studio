# Course Experiment Diagnostic Baseline

This is an **electrical topology preflight**, not Cadence DRC, LVS, PEX, post-layout simulation or a native layout generator.

## Sources and fixtures

- `exp1_common_source.json`: representative common-source amplifier from Experiment 1 descriptions. **Only one of the four required amplifier variants.** It is not an exported cellview netlist.
- `exp2_two_stage_opamp.json`: eight-MOS topology transcribed from the corrected `Experiment2_Netlist_Report.docx` reference (M1–M8), with Miller capacitor, nulling resistor and load. Use exported native netlist to verify naming and widths before physical layout.
- `exp3_divider_blocks.json`: four hierarchical functional blocks from the Experiment 3 report. **Not transistor-level**; cannot detect incorrect transmission-gate internals or missing inverter bulk ties.

## Current preflight rules

- Unique device IDs; required MOS d/g/s/b terminals; two-terminal passives.
- Power and ground alias collisions.
- PMOS bulk-to-ground / NMOS bulk-to-supply hard errors.
- Bulk/source differences, gate-source shorts, dangling single-terminal nets and gate-only nets as review warnings.
- Recognize complementary PMOS/NMOS inverter topology with shared input/output and correct rail ties.
- In the viewer, pairwise interstage polyline intersection detection and exportable findings.

## Next required checks by experiment

1. **EXP1**: four amplifier fixtures from actual native Spectre netlists, inspect input coupling and bias dividers, common-gate input-to-source, follower output-to-source, cascode stacked drain/source and gate bias.
2. **EXP2**: device pair matching and common-centroid placement hints; bias mirror M1/M2/M3, differential input M4/M5, PMOS mirror M6/M7, PMOS second stage M8, series Cc/Rz, output CL. Guard against alternative old M3/M9 label conventions.
3. **EXP3**: expand inverter and transmission-gate subcells, check complementary clock polarity, master/slave phase, QBAR-to-D feedback, rail ties, load, and preserve short/low-capacitance CK/CKN routes. Native PDK, extracted parasitics and timing are essential.

## Validation status

Code committed to feature branch. Neither browser regression nor Cadence physical verification has been run in the user's VM. Treat all electrical warnings as heuristic and all untested paths as provisional.

## Run

From repository root: `python -m http.server 8765`; open `http://localhost:8765/viewer/`. Use EXP1/EXP2/EXP3 buttons to load fixtures, inspect diagnostics, export JSON and SVG. Native netlists must replace illustrative fixtures before signoff.
