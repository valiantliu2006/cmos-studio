# R8 complementary parallel switch presentation

A complementary transmission gate whose PMOS and NMOS share the same two
channel endpoints is a **parallel** pair, not a serial source/drain
stack. Do not exchange the actual D/S or gate role to get a prettier image.
Match exact shared channel ends first (preserve order if both are the same),
then shared drain and gate, then shared drain. Place PMOS above NMOS.
Two TGs sharing a latch node must not cause the wrong device pair to be
matched by name order. For small dual-TG stages, additionally evaluate
rail-first and boundary-first wiring candidates even if supply ports are
already attached, to improve the number of real connected terminals and
same-net components. Keep all exact source identity/geometry audits.

This is logical schematic presentation only. A named terminal island is
not a physical metal connection; no original circuit, native PDK or
Spectre waveform is altered.

## Bounded rollout
Use the new pairing only for compact views with at most 16 devices that
contain a true parallel complementary channel. Retain the previously
validated arrangement for larger flat overview circuits rather than
regressing their existing wire coverage. The 25-device divider fixture
is specifically guarded by the existing full-scale routing regression.

On the same 25 independently audited reconstructed reference inputs,
22 geometries were unchanged. MASTER-flat wired terminals 22→28,
boundary ports 4→6/6, logical islands 19→12. DFF-flat terminals 41→47,
boundary 7/7 unchanged, islands 36→29. SLAVE-flat terminals 24→23,
boundaries 7/7 and islands 18 unchanged; the ordered complementary pairs
are easier to read. Large CORE-flat geometry was retained (66 wired
terminals, 4/4 boundaries), and the 25-device divider regression passed.
All actual SVG outputs were re-exported and checked against the supplied
references, not native OA. The main preview remains read-only.
