# Physical preview: synthetic technology engineering results (2026-12-28)

Real Python routing and independent rectangle/via extraction on independently authored reference topologies, not native PDK signoff. All source terminals include boundary ports. wire_count counts merged collinear segments. DBU below is synthetic, not actual foundry units.

|Case|Devices|Terminals|Nets|Segments|Vias|Length (DBU)|Order 0 cost|Selected cost|
|---|---:|---:|---:|---:|---:|---:|---:|---:|
|INV|2|12|4|19|3|688|944|880|
|TG|2|14|6|22|7|768|1360|1216|
|EXP1_cs|7|20|6|32|8|1552|2064|2064|
|EXP1_cg|8|22|7|34|8|2016|2704|2528|
|EXP1_sf|7|20|6|38|7|1856|2560|2304|
|EXP1_cascode|10|28|8|41|16|2832|4016|3856|
|EXP2|11|43|10|97|29|4208|6064|6064|
|EXP3|25|102|13|225|68|9120|13472|13472|
|CHAIN24|48|196|27|479|96|13504|20016|19648|
|FEEDBACK8|17|70|11|163|36|5360|7872|7664|

All ten cases have zero opens, different-net conflicts or declared obstruction conflicts, under the supplied synthetic rules. EXP3 order 1 failed on CORE_VDD and was rejected; order 0 passed. No result claims DRC, LVS or PEX, all NOT_RUN.

The preview is not a polished physical mask: device boxes are opaque, and placement in these tests is authored per-stage. Real power rails, symmetry/analog matching, stagewise geometry and native PCell export are still future work.
