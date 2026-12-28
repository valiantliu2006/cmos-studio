# Native schematic staging (r4, read-only)

This is a **manifest validator and logical preview**, not a Virtuoso bridge or
SKILL executor. It can make the source contract explicit before touching the
waveform-producing circuit. The input is a caller-supplied export, not a claim
that a live OA source, PDK or target has been inspected. No native file, cell,
parameter or connection is modified. No DRC/LVS/PEX result is fabricated.

## Source snapshot contract

The live exporter must supply the entire schematic cell's original identity,
all instances with exact master library/cell/view and exact stored property
values (retain types and expressions), all native terminal names with explicit
canonical role and net name, and all native port names with their net and
direction/supply category. This contract describes one cell's instances;
a hierarchical instance is represented as a subcircuit and must have every
terminal explicitly mapped. Do not flatten or substitute a device by inference.

Example (fictional identifiers, not a foundry PDK):

```json
{
  "schema":"cmos-native-schematic-source-v1",
  "source":{"library":"mock_lab","cell":"inv_original","view":"schematic"},
  "instances":[
    {"name":"MP","kind":"pmos",
     "master":{"library":"mock_pdk","cell":"pmos","view":"symbol"},
     "terminals":[{"name":"D","role":"d","net":"Y"},
                  {"name":"G","role":"g","net":"A"},
                  {"name":"S","role":"s","net":"VDD"},
                  {"name":"B","role":"b","net":"VDD"}],
     "parameters":{"w":"2u","l":"180n","m":1}},
    {"name":"MN","kind":"nmos",
     "master":{"library":"mock_pdk","cell":"nmos","view":"symbol"},
     "terminals":[{"name":"D","role":"d","net":"Y"},
                  {"name":"G","role":"g","net":"A"},
                  {"name":"S","role":"s","net":"VSS"},
                  {"name":"B","role":"b","net":"VSS"}],
     "parameters":{"w":"1u","l":"180n","m":1}}
  ],
  "ports":{"inputs":[{"name":"A","net":"A"}],"outputs":[{"name":"Y","net":"Y"}],
           "power":[{"name":"VDD","net":"VDD"}],"ground":[{"name":"VSS","net":"VSS"}]}
}
```

The caller obtains `expected_source_sha256` with the canonical encoding
`cmoslab.native_schematic.digest(snapshot)` (UTF-8 JSON, sorted object keys,
compact separators, no NaN/Infinity; lists keep order). Record that digest at
export and do not recompute it over a modified snapshot to bypass a mismatch.
A digest freezes supplied bytes semantically; it cannot establish source
authenticity or prove the caller exported all properties. Native terminal
roles must be explicit. Multiple distinct native ports on the same net are
currently rejected rather than collapsed; non-supported device types and lost
MOS D/G/S/B are rejected.

The MCP tool `cmos_native_schematic_dry_run` accepts this `source`, explicit
stage descriptions (e.g. `[{"id":"inv","devices":["MP","MN"],"inputs":["A"],"outputs":["Y"]}]`),
a distinct `target` library/cell/view for a work copy, the source digest, and
a new output name. It returns a canonical JSON manifest and exact logical
SVG. The manifest holds the original source, role-to-native-terminal mapping,
full native properties, exact logical grid and net islands, digests and
required live acceptance checks. Source/view mismatch, same target, wrong
digest, duplicate native pin, missing MOS role, missing properties, ambiguous
ports and overwrite of preview output are rejected.

## Native bridge gate

A live adapter must independently re-export and compare the source, resolve
master origins, all real pins and legal orientations against native geometry,
confirm **resolved** target is absent (including library aliases), and map
logical grid coordinates to native units. A logical pixel coordinate is not an
OA coordinate; no universal grid/origin assumed. Use original device master
and actual pins; preserve parameters and all source net identities, including
body terminals. Generate standard thin signal wires and real net labels, not
bus strokes, ordinary text or arbitrary drawing rectangles.

Only a new working copy may be edited. A later adapter needs explicit
transaction/rollback semantics, native `schCheck`, exact exported before/after
net, master, parameter, terminal and port comparisons, original Spectre test
bench rerun, and native physical/LVS/PEX checks where applicable. Abort on any
mismatch. Do not write/overwrite the user's source or original simulation
files. These operations are **not performed** by r4. Source authenticity,
target absence, native pin geometry, native netlist readback, schCheck,
Spectre, DRC, LVS and PEX remain NOT_RUN. The stdio test uses a fictional mock
export and verifies rejection behavior, not Virtuoso compatibility.
