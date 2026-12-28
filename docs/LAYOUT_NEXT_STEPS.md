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
