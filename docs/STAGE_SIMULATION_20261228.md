# Stage-first simulation review — 2026-12-28

## Scope
A JavaScript mirror of the stage graph / strongly-connected-component / interval-channel reservation algorithm was executed in the assistant tool runtime. This is **algorithm-level simulation**, not execution of the committed Python regression suite, not rendered SVG inspection, and not Virtuoso validation.

| Scenario | Stages | Nets | Reserved stage/lane cells | Collisions in simulated reservation map |
|---|---:|---:|---:|---:|
| Single inverter | 1 | 2 | 2 | 0 |
| Two inverters | 2 | 3 | 4 | 0 |
| Eight-stage chain | 8 | 9 | 16 | 0 |
| 24-stage chain | 24 | 25 | 48 | 0 |
| 64-stage chain | 64 | 65 | 128 | 0 |
| 128-stage chain | 128 | 129 | 256 | 0 |
| 24-stage long fanout | 24 | 25 | 70 | 0 |
| 24-stage feedback ring | 1 SCC block | 25 | 25 | 0 |

## Findings
- Stage-first ordering and per-stage lane reservations prevent two distinct nets from occupying the **same abstract channel slot** in the tested scenarios.
- Long fanout increases channel pressure.
- Feedback SCC condensation preserves dependency cycles but collapses the 24-stage feedback ring into one abstract block; **it is not yet a satisfactory physical placement**.
- Abstract channel collision = 0 does not prove no SVG text overlaps, physical metal crossings, shorts, or design-rule violations.
- No PDK, native Cadence cellview, DRC/LVS/PEX logs, or VMware environment were available to run signoff.
- The Python unit tests were committed but not executed in this runtime; they must be run in the ZCode environment before claiming a green regression suite.

## Next implementation milestones
1. Implement internal SCC placement with stable horizontal positions, dedicated top/bottom feedback channels and routing escape ports.
2. Build real orthogonal geometry with obstacle occupancy and crossing/overlap checks, not just interval coloring.
3. Extract stage boundaries automatically from verified device connectivity with a human-reviewable ambiguity report.
4. Add rendering tests for multi-stage differential pairs, mirrors, op-amps, mixed feedback, bus fanout, and high-degree nets.
5. Only then add Cadence native layout staging, PDK-specific placement constraints, and DRC/LVS/PEX report-driven repair.
