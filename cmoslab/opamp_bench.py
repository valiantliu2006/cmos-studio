"""Independent, inspectable SPICE stimuli for a confirmed new Miller candidate.

The SPICE templates intentionally require an explicit model mapping and measured
DC offset. Never run the solver-DSL design.sp as SPICE or silently mix models.
The ideal reference is a defined linear single-pole circuit, not analogLib.
"""
from __future__ import annotations
import hashlib
import json
import math
from pathlib import Path


def _n(value):
    if type(value) not in (int,float) or not math.isfinite(value):
        raise ValueError("Expected finite scalar in bench")
    return str(value)  # shortest round-trippable scalar, without display noise


def _deck(title, body, statements):
    return "* "+title+"\n"+body+"\n"+"\n".join(statements)+"\n.end\n"


def build(core, spec, requirements, parameters, destination):
    """Build only from the same frozen core and explicit known port ordering."""
    port_order=["vinp","vinn","vb","out","vdd","vss"]
    if spec.get("port_order") != port_order:
        raise ValueError("Unexpected Miller formal port order; no inferred pin mapping")
    if not isinstance(core,str) or ".subckt cs_miller "+" ".join(port_order) not in core.splitlines():
        raise ValueError("Expected exact confirmed cs_miller core")
    if len(spec.get("devices",[]))!=10:
        raise ValueError("Expected conventional eight-MOS/two-passive candidate")
    vdd=requirements["supply_v"]; cm=vdd/2; cl=requirements["load_f"]; ib=parameters["ib"]
    if not all(type(k) in (float,int) and math.isfinite(k) and k>0 for k in (vdd,cl,ib)):
        raise ValueError("Positive finite VDD, CL and IBIAS required")
    rail=f"VDD vdd 0 {_n(vdd)}"
    fixture=f"IBIAS vdd vb {_n(ib)}\nCL out 0 {_n(cl)}"
    if requirements.get("load_ohm") is not None:
        fixture+=f"\nRL out 0 {_n(requirements['load_ohm'])}"
    include=".include models.inc\n.include core.sp"
    # Source current enters the diode-connected bias port from VDD.
    follower=f"{include}\n{rail}\nVCM vinp 0 {_n(cm)}\nXDUT vinp out vb out vdd 0 cs_miller\n{fixture}"
    # In an open-loop measurement equal DC input voltages do not in general
    # center the output. Find the *actual* follower's bias first, then set
    # the negative-input DC source from that result and recheck .op.
    open_common=f"{include}\n.include open_bias.inc\n{rail}\nXDUT vinp vinn vb out vdd 0 cs_miller\n{fixture}"
    open_dc_ac=f"{open_common}\nVP vinp 0 DC {_n(cm)} AC 0.5 0\nVN vinn 0 DC {{VMINUS_DC}} AC 0.5 180"
    open_tr=f"{open_common}\nVP vinp 0 DC {_n(cm)} SIN({_n(cm)} 100u 1meg)\nVN vinn 0 DC {{VMINUS_DC}} SIN({{VMINUS_DC}} 100u 1meg 0 0 180)"
    # Independent, identical resistor network for the two closed-loop cases.
    # Both external sources drive a fully differential stimulus; the summing
    # node is NOT ground. Values are explicit example settings, not DUT sizing.
    feedback="RP stim_p vinp 100\nRN stim_n vinn 100\nRF out vinn 100k"
    closed_ac=f"VP stim_p 0 DC {_n(cm)} AC 0.5 0\nVN stim_n 0 DC {_n(cm)} AC 0.5 180\n{feedback}"
    closed_tr=f"VP stim_p 0 DC {_n(cm)} SIN({_n(cm)} 100u 1meg)\nVN stim_n 0 DC {_n(cm)} SIN({_n(cm)} 100u 1meg 0 0 180)\n{feedback}"
    miller=f"{include}\n{rail}\nXDUT vinp vinn vb out vdd 0 cs_miller\n{fixture}"
    # The 1000x feedback network can amplify tiny input offset until the
    # output clips. Preserve the equal-DC reference as a separate evidence
    # run. A trimmed comparison uses the actual follower DC anchor and
    # explicitly verifies the resulting closed-loop .op again.
    trimmed=miller+"\n.include open_bias.inc"
    trimmed_ac=closed_ac.replace("VN stim_n 0 DC "+_n(cm),"VN stim_n 0 DC {VMINUS_DC}")
    trimmed_tr=closed_tr.replace("VN stim_n 0 DC "+_n(cm)+" SIN("+_n(cm),
                                 "VN stim_n 0 DC {VMINUS_DC} SIN({VMINUS_DC}")
    # A0 and single-pole f_p yield |A(j2pi*fu)| very close to one.
    # No clipping or slew-rate model: AC reference, not a foundry/library model.
    a0=835000.; fu=1e9; fp=fu/math.sqrt(a0*a0-1); rp=1e3
    cp=1/(2*math.pi*fp*rp)
    ideal=f"""VDD vdd 0 {_n(vdd)}
VREF ref 0 {_n(cm)}
RIN vinp vinn 1meg
EGAIN gain 0 vinp vinn {_n(a0)}
RPOLE gain pole {_n(rp)}
CPOLE pole 0 {_n(cp)}
EBUF internal ref pole 0 1
ROUT internal out 80
CL out 0 {_n(cl)}"""
    if requirements.get("load_ohm") is not None:
        ideal+=f"\nRL out 0 {_n(requirements['load_ohm'])}"
    ac=[".op",".ac dec 100 10 10G"]
    tran=[".op",".tran 2n 10u 0 2n"]
    files={
        "core.sp":core,
        "bias_follower.sp":_deck("Find actual follower DC bias, export V(out) and all operating points",follower,[".op"]),
        "icmr_follower.sp":_deck("Measure actual loaded unity follower common-mode sweep; save all eight MOS operating regions",follower,[".dc VCM 0.7 1.5 0.01"]),
        "open_ac.sp":_deck("True open-loop differential AC, calibrated negative input DC offset required",open_dc_ac,ac),
        "open_tran.sp":_deck("Open-loop differential sine, 200uV peak differential at 1MHz",open_tr,tran),
        "miller_closed_untrimmed.sp":_deck("Equal external DC inputs: check offset amplification and rail clipping first",miller+"\n"+closed_ac,ac),
        "miller_closed_ac.sp":_deck("Closed-loop Miller AC with explicitly calibrated DC offset",trimmed+"\n"+trimmed_ac,ac),
        "miller_closed_tran.sp":_deck("Closed-loop Miller transient with explicitly calibrated DC offset",trimmed+"\n"+trimmed_tr,tran),
        "ideal_closed_ac.sp":_deck("Independent ideal linear single-pole reference; not analogLib",ideal+"\n"+closed_ac,ac),
        "ideal_closed_tran.sp":_deck("Linear reference transient; no clipping/slew limit",ideal+"\n"+closed_tr,tran),
        "models.inc.example":"* Intentionally not an active include. Create models.inc with actual authorized PDK mapping.\n* nmos/pmos in core.sp are generic placeholders, not installed model names.\n* Work on a separate copy for foundry model/CDF mapping and preserve electrical roles and W/L.\n",
        "open_bias.inc.example":"* NOT executable: first run bias_follower.sp on the same real models/supply/load.\n* Set actual converged follower output as the negative-input DC voltage:\n* .param VMINUS_DC=<actual follower output in volts>\n* Save as open_bias.inc in the new copy; re-run open-loop DC and inspect all eight MOS.\n",
    }
    root=Path(destination);root.mkdir(parents=True,exist_ok=False)
    for filename,body in files.items():
        (root/filename).write_bytes(body.encode("utf-8"))
    manifest=dict(status="TEMPLATES_PREPARED_NOT_SIMULATED",actual_pdk="NOT_RUN",native_virtuoso="NOT_RUN",
        native_source_verified=False,signoff="NOT_RUN",core_sha256=hashlib.sha256(core.encode()).hexdigest(),
        dut_port_order=port_order,supply_v=vdd,load_f=cl,load_ohm=requirements.get("load_ohm"),
        bias_a=ib,nominal_positive_input_v=cm,open_negative_dc="ACTUAL_FOLLOWER_OUTPUT_REQUIRED",
        input_ac_each_v=.5,input_ac_phase_deg=[0,180],sine_each_peak_v=100e-6,sine_frequency_hz=1e6,
        closed_feedback_ohm={"rp":100,"rn":100,"rf":100000},feedback_scope="EXAMPLE_SETTINGS_CHECK_ACTUAL_COURSE",
        closed_bias="UNTRIMMED_EQUAL_DC_REFERENCE_AND_SEPARATE_ACTUAL_FOLLOWER_TRIMMED_COMPARISON",
        ideal_reference={"scope":"LINEAR_SINGLE_POLE_NOT_ANALOG_LIB","a0":a0,"unity_hz":fu,"input_differential_ohm":1e6,"output_ohm":80,"clipping":False,"slew_limit":False},
        required_missing_files=["models.inc","open_bias.inc"],files={k:hashlib.sha256(v.encode()).hexdigest() for k,v in files.items()})
    (root/"bench_manifest.json").write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    (root/"README.md").write_text("""# Two-stage op-amp test benches (new candidate, not sign-off)

These decks contain standard SPICE stimuli, not the plugin's tuning DSL. Execute
from this directory or a new copy with an authorized, actual model adapter.
The original core.sp is an exact copy of the confirmed candidate. Keep it
frozen; if mapping PDK model names or width/finger semantics, save a separate
mapped work copy and independently check the device/terminal/value mapping.
Do not silently replace or edit the original successful Virtuoso circuit.
No models.inc or open_bias.inc is generated: both must be supplied explicitly.

1. **DC anchor:** in the actual PDK run bias_follower.sp (unity-gain feedback).
   Export the actual output voltage, and check all eight MOS are on/saturated.
   On the very same models/VDD/load/current set open_bias.inc from this output;
   re-run open-loop .op and verify output is interior and all MOS are saturated.
   Do not trust an equal input offset or reuse the offset across corners.
2. **Open loop:** open_ac.sp (0.5 V / 0° and 0.5 V / 180°) and open_tran.sp
   (+/-100 µV peak each at 1 MHz). These are two different analyses.
   Normalize complex Vout by complex V(vinp)-V(vinn), not Vout alone.
   Report low-frequency gain, first -3 dB crossing, actual unity crossing
   and unity-feedback phase-margin estimate; use actual loop analysis (e.g.
   native Spectre stb with correctly inserted probe) for arbitrary loop gain.
3. **Common mode:** icmr_follower.sp, with every MOS's actual operating region
   exported at each sampled VCM and output tracking checked. For a full range
   characterization, extend the sweep only within the permitted supply range.
4. **Closed loop:** both external inputs are driven in differential mode.
   RP=RN=100 ohm, RF=100k ohm are explicit example settings. The summing
   junction is not a ground connection. Use actual experiment settings if
   different. First run miller_closed_untrimmed.sp with equal external DC
   inputs; retain any rail clipping and failed operating region as evidence.
   A high closed-loop gain can amplify even millivolts of input offset.
   Separate miller_closed_ac/tran.sp use the actual follower output as
   negative source DC bias; their AC/sine differential stimuli and feedback
   resistors stay the same. Recheck .op for the trimmed circuit (all MOS,
   output headroom); label it as DC trimmed, not an untrimmed success.
   Measure Vout / (Vstim_p - Vstim_n), not the internal error.
   For a single-ended comparison ground the other *AC* source at its DC
   common mode and state the changed stimulus. Compare the same load and
   feedback network on the ideal reference and actual DUT. A linear ideal
   model is included for portable AC comparison; it does not reproduce the
   actual Cadence ideal-opamp symbol, saturation or slew-rate behavior.
5. Export real/imaginary phasors in SI units: CSV columns
   freq_hz,vp_re_v,vp_im_v,vn_re_v,vn_im_v,out_re_v,out_im_v
   (vp/vn refer to the sources at the measurement boundary above).
   Use cmos_opamp_measure in open_ac or closed_ac mode. For transient use
   time_s,vp_v,vn_v,out_v; choose a settled interval and the real signal frequency.
   For common mode use vcm_v,vout_v,m1_sat,...,m8_sat, each flag 0/1 from
   actual simulator operating region plus conduction evidence. Verify the
   device mapping first. Report any missing evidence as NOT_RUN.
6. Actual Virtuoso/Spectre: use the authorized native symbol and PDK models,
   map all pins, keep a new work library, run actual DC/op/AC/tran, capture
   waves and logs, check CDF and schematic (and required physical validation).
   SPICE templates are not a claim that a particular Spectre version's import
   or model syntax has run. No local simulation runs automatically.
""",encoding="utf-8")
    return manifest,{f"opamp_bench_{k}":str(root/k) for k in (*files,"bench_manifest.json","README.md")}


def fixture_view(core, manifest, destination, *, closed=True):
    """Select the DUT and its real resistor/current/load network as a
    hierarchy. The external driven sources remain explicit ports; actual
    transient/DC/AC source definitions remain in the SPICE test decks.
    """
    from . import hierarchical_draw as H
    top="miller_closed_fixture" if closed else "miller_open_fixture"
    inputs=["stim_p","stim_n"] if closed else ["vinp","vinn"]
    ports={"inputs":inputs,"outputs":["out"],"power":["vdd"],"ground":["vss"]}
    order=inputs+["out","vdd","vss"]
    rows=[f".subckt {top} "+" ".join(order),
          "XDUT vinp vinn vb out vdd vss cs_miller",
          "IBIAS vdd vb "+_n(manifest["bias_a"]),"CL out vss "+_n(manifest["load_f"])]
    if manifest["load_ohm"] is not None:rows.append("RL out vss "+_n(manifest["load_ohm"]))
    if closed:
        rows+=["RP stim_p vinp 100","RN stim_n vinn 100","RF out vinn 100k"]
    rows+=[f".ends {top}",".end"]
    netlist=core+"\n".join(rows)+"\n"
    directions={"cs_miller":{"vinp":"I","vinn":"I","vb":"I","out":"O","vdd":"B","vss":"B"},
                top:{n:"I" for n in inputs}|{"out":"O","vdd":"B","vss":"B"}}
    args=dict(netlist=netlist,model_types={"nmos":"nmos","pmos":"pmos"},ports=ports,top=top,port_directions=directions)
    frozen=H.prepare(**args)
    # Child definition is the original confirmed core, preserved verbatim
    # in original.sp; both source and actual hierarchy independent readback.
    receipt=H.build(**args,expected_source_sha256=frozen["source_sha256"],destination=destination)
    status=receipt["native_xschem_hierarchy"]["comparison"]
    output={"scope":"FIXTURE_NETWORK_EXTERNAL_STIMULUS_PORTS_ONLY","native_virtuoso":"NOT_RUN",
        "hierarchy_source_sha256":frozen["source_sha256"],"core_sha256":manifest["core_sha256"],
        "native_xschem_hierarchy":status,"expanded_readback":receipt["expanded_preview"]["verification"]["xschem_netlist"],
        "top_template":receipt["cell_views"][top]["template"],"source_terminals":receipt["cell_views"][top]["source_terminals"],
        "note":"External stimuli are explicit ports; no DC/AC/tran simulation or PDK claim."}
    root=Path(destination)
    (root/"fixture_view.json").write_text(json.dumps(output,indent=2),encoding="utf-8")
    # Keep each child file together, not a single top .sch without symbols.
    files={str(p.relative_to(root)):str(p) for p in root.rglob("*") if p.is_file()}
    return output,files
