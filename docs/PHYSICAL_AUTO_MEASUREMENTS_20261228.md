# Automatic stage physical preview: synthetic results (2026-12-28)

Real Python automatic placement and routed metal. Every candidate scored only after complete independent geometry audit; all result JSONs were read back and re-audited. Source terminals include boundary ports. All ten references have two continuous metal rails and zero opens/cross-net/obstruction conflicts under synthetic rules.

|Case|Devices|Terminals|Nets|Rails|Segments|Vias|Length (DBU)|Canvas DBU²|Baseline cost|Chosen cost|
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
|INV|2|12|4|2|20|4|944|47872|1478|1387|
|TG|2|14|6|2|16|6|1008|47872|1830|1579|
|EXP1_cs|7|20|6|2|30|8|2656|152064|4548|3762|
|EXP1_cg|8|22|7|2|34|13|3104|186624|5658|4665|
|EXP1_sf|7|20|6|2|33|10|2704|152064|4772|3938|
|EXP1_cascode|10|28|8|2|48|16|3712|186624|6870|5465|
|EXP2|11|43|10|2|80|19|4656|228096|7788|6763|
|EXP3|25|102|13|2|218|63|11408|352512|19170|16817|
|CHAIN24|48|196|27|2|410|52|20816|686592|26826|26826|
|FEEDBACK8|17|70|11|2|143|26|8256|325632|11192|11192|

Baseline = actual column-first-gap2 route **with the same explicit rails**. Selected cost improved on eight/eight lab reference cases; the two stress cases used a 2-candidate budget and selected the baseline. Cost includes area and a geometric via penalty; not electrical performance.

EXP3: one candidate yields 352,512 DBU² vs 545,280 baseline (-35.4%), length 11,408 vs 13,072 (-12.7%), vias 63 vs 62 (+1), combined cost 16,817 vs 19,170 (-12.3%). Previous r2 manual-placement result had 68 vias and no explicit full-width rails; its length is not a like-for-like baseline.

EXP2: 19 vs 25 vias and length 4,656 vs 5,360; area increased from 211,968 to 228,096. This explicit tradeoff is visible in the objective.

Distinct supply fixture: VDD, VSS, AVDD, AGND four different physical horizontal tracks retained; deletion of a trunk wire fails audit. Additional standalone check with VDD on M3 and VSS on M2 passed with 20 terminals, 10 vias and 2 trunks. Reversed device and per-stage device-list order, instance rename, legal orientation subset, and missing master/port rules tested.

No actual native PDK or DRC/LVS/PEX evidence. Preview is experimental and no native write is performed.

Additional standalone exact variant test: one PMOS uses an explicitly
asymmetric bbox `[-35,-19,19,35]`, explicit w=2u/l=180n metadata and
only MY orientation. Automatic placement and serialized source identity
passed with 20 terminals, 33 metal segments, 9 vias and two continuous
rails. These values are synthetic-metadata fixtures, not actual PDK sizing.

Independent repeat via scripts/benchmark_physical_auto.py produced all ten JSON, SVG and HTML files byte-for-byte identical; measurement records matched except elapsed runtime.
