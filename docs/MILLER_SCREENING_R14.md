# R14 — Model screening, not sign-off

The previous design pipeline minimized the optimizer residual, then compared
only the final LP/LM point with the initial point. Individual requirements
could get worse even if the weighted loss improved. The new pipeline
nominates real feasible scan and accepted LM points, always retains the
initial and final optimizer points, and independently re-reads up to ten
unique serialized decks with full analysis. Selection ranks electrical
feasibility, unmet hard requirements, normalized squared gap, then power. Among extended Miller candidates
that satisfy all primary targets, same-deck secondary-model feasibility
and target agreement break the tie before power.
The shortlist is bounded, not exhaustive; all evaluated shortlist results
are retained in design.json.

ICMR is the connected range around an electrically valid operating point,
not the interval of a subset of devices that happened to be conducting.
A pre-existing triode or cutoff device invalidates the entire measurement.
Every reference device must retain saturation and conduction at each step.
Miller screening uses unity follower DC bias; equal-input-shift sweeps
are recorded but do not substitute for that measurement. Step size and
limiting device are part of the receipt.

For new Miller candidates, the extended sizing profile keeps the same
eight-transistor topology and adds bias reference width, tail width,
common bias mirror length, and stage-two sink length. Approximate design
levers are:

- Reducing the tail overdrive through the reference device W/L increases
  common-mode headroom; changing the tail size adjusts current.
- The input pair and active load jointly determine gm, gain and internal
  node voltage; the P/N current-mirror ratios affect the high end of ICMR.
- Reducing the second-stage output resistance can reduce excess DC gain
  and raise dominant-pole bandwidth while preserving the required DC gain.
- The series Miller capacitor and nulling resistor adjust crossover and
  phase margin; the output transistor size determines both gm and loading.

For a dominant-pole approximation, UGB ≈ A0 · f3dB. An excessively large
DC gain can therefore violate the required open-loop bandwidth even when
UGB is within its interval. Use actual pole/zero and phase measurements,
not this approximation alone.

An illustrative bounded CPU search located a seed that satisfied all six
primary first-order numerical checks on smic018_typ. The same W/L deck on
the archived smic018_tt approximation did not meet open-loop bandwidth.
The primary status is explicitly model-scoped; a same-deck model_crosscheck
is returned separately and must not be described as actual process sign-off.
Small overdrive and equivalent total channel widths make PDK model,
finger definition and legal CDF geometry especially important.

The extended profile is the default for **new course** candidates only.
cmos_design retains the previous standard template unless extended is
selected; all redraws preserve the original profile and model card. Do not
replace original successful schematics or measured waveforms. Use actual
local PDK, DC operating points, differential AC gain/phase, input common-mode
sweep, transient and closed-loop testbenches to confirm the final design.
No licensed Cadence or actual PDK simulation was run for this screening.

Optimized full-precision literals may overflow the standard Xschem symbol
text. The conventional Miller view also has a separate native name-only
presentation copy. It uses Xschem's existing hide_texts property and dynamic
@name floaters (no embedded Tcl or rounded electrical values). The normal
editable schematic stays untouched. The presentation copy is independently
netlisted and compared against all exact source terminals and parameters;
the copy is not returned as verified if that readback fails. Inspect the
device property dialog and parameter table for exact values. Layout is
limited to this short-ID vertical Miller geometry.
