# r4 schematic actual measurements (2026-12-28)

Original r3 fixed commit `caa88d485bec405a63c7231e46d6ecbc6aa3058f`
versus the current r4 **actual selected export**, same authored reference
topologies. r3 `plan(spec)` and r4 `export(spec)` selected optimized
geometry in every case. Units are logical pixels, not silicon dimensions.
Extra real wires can increase total length while reducing label cuts; do not
interpret an increase as a physical parasitic measurement. Sources are
representative independent fixtures, not the user's original native cells.

| Case | Real-wired device terminals r3→r4 | Net islands r3→r4 | Wire length px r3→r4 | Visible labels r3→r4 |
|---|---:|---:|---:|---:|
| exp3_divider_blocks | 7 → 8 | 22 → 21 | 1880 → 2640 | 30 → 29 |
| exp2_two_stage_opamp | 18 → 31 | 30 → 22 | 4910 → 5230 | 45 → 36 |
| exp1_common_source | 10 → 12 | 12 → 11 | 3450 → 2690 | 23 → 21 |
| amp_cs | 9 → 13 | 13 → 10 | 2760 → 2520 | 23 → 19 |
| amp_cg | 11 → 14 | 14 → 12 | 2900 → 2990 | 25 → 22 |
| amp_sf | 8 → 12 | 14 → 11 | 2730 → 2450 | 24 → 20 |
| amp_cascode | 14 → 17 | 19 → 16 | 3640 → 4220 | 32 → 28 |
| divider | 47 → 71 | 67 → 55 | 13020 → 13360 | 104 → 91 |
| chain128 | 509 → 1015 | 646 → 393 | 85420 → 92960 | 1031 → 777 |
| feedback2 | 9 → 15 | 14 → 11 | 2760 → 2610 | 22 → 18 |
| feedback8 | 32 → 64 | 45 → 29 | 6180 → 6300 | 71 → 54 |

The two-stage feedback N2 is a single real connected island including output;
the eight-stage N8 feedback is cut into exactly two same-name logical islands.
EXP3 fully transistor-level: 98 device terminals, 4 boundary ports, 71 real
wired terminals (47 before), 55 islands (67 before). The 128-stage stress
case now has 1015/1024 real-wired terminals and 393 islands vs 509/1024 and
646. Distinct net labels are exact, including node 0 and AGND; labels are not
physical connections. Each selected SVG has independently tested unit
segments, no cross-net intersections, no conservative visible-text collisions,
and every extracted connected component has its exact visible net label.

Some analog bias/rail points remain name-connected and full-width drawings
are still wide; split display sheets help. Neither logical nor synthetic
physical preview is a native CAD result. Real source/target verification,
native schematic check, DRC/LVS/PEX and post-layout simulations NOT_RUN.
