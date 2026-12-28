# Actual offline geometry measurements (2026-12-28)

Fixed pre-change baseline: a2b0ec2598caf29715556b257493a12bbfc3ba1f. New code on feature branch only. Standard reference fixtures, not native Cadence results. Each row passed exact source terminal mapping, grid-wire validation, zero cross-net wire intersections, and zero conservative text overlaps. DRC/LVS/PEX not run. Geometry units px, not microns.

| Case | Devices | Terminals | Unit wire edges | Wired terminals | Logical islands | Selected optimized candidate | Display sheets |
|---|---:|---:|---:|---:|---:|---|---:|
| exp3_divider_blocks | 4 | 22 | 188 | 7 | 22 | True | 0 |
| exp2_two_stage_opamp | 11 | 38 | 491 | 18 | 30 | True | 0 |
| exp1_common_source | 7 | 16 | 345 | 10 | 12 | True | 0 |
| exp1_cs_reference | 7 | 16 | 276 | 9 | 13 | True | 0 |
| exp1_cg_reference | 8 | 18 | 290 | 11 | 14 | True | 0 |
| exp1_sf_reference | 7 | 16 | 273 | 8 | 14 | True | 0 |
| exp1_cascode_reference | 10 | 24 | 364 | 14 | 19 | True | 0 |
| exp3_transistor_reference | 25 | 98 | 1302 | 47 | 67 | True | 4 |
| chain_24 | 48 | 192 | 1612 | 94 | 125 | stress only | 0 |
| chain_64 | 128 | 512 | 4212 | 254 | 325 | stress only | 0 |
| chain_128 | 256 | 1024 | 8542 | 509 | 646 | stress only | 0 |

The 128-stage experiment evaluates actual geometry and pin identity; it is not a runtime measurement for a PDK layout. A large number of logical islands remains an engineering improvement target. There is no evidence of physical connectivity, parasitics or signoff.
