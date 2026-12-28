"""Standard, separate test benches for confirmed new EXP1/EXP3 candidates.

Not a PDK adapter, simulation result, or modification to a prior OA design.
The byte-identical core is retained even when a separate fixture is generated.
"""
from __future__ import annotations
import hashlib
import json
import math
from pathlib import Path

AMP = ("cs","cg","sf","cascode")
FAMILIES = AMP + ("inv","tg","div2")


def _num(x):
    if type(x) not in (float,int) or not math.isfinite(x):
        raise ValueError("Expected finite bench scalar")
    return str(x)


def _pos(x):
    if type(x) not in (float,int) or not math.isfinite(x) or x<=0:
        raise ValueError("Expected positive bench scalar")
    return _num(x)


def _deck(title, body, analyses):
    return "* "+title+"\n"+body+"\n"+"\n".join(analyses)+"\n.end\n"


def _include():
    return ".include models.inc\n.include core.sp"


def _load(req,cl_default=None,*,core_has_rl=False):
    cl=req.get("load_f")
    if cl is None:cl=cl_default
    rl=req.get("load_ohm")
    return ("\nCL out 0 "+_pos(cl) if cl is not None else "")+(
        "\nRL out 0 "+_pos(rl) if rl is not None and not core_has_rl else "")


def _tran(f,periods=64):
    _pos(f)
    # Explicit maximum step, not only nominal output interval.
    h=_num(1/(200*f))
    return ".tran "+h+" "+_num(periods/f)+" 0 "+h


def _amp(core, req, family):
    v=req["supply_v"];cm=v/2
    _pos(v);_pos(req["load_ohm"])
    body=_include()+f"\nVDD vdd 0 {_num(v)}\nXDUT vin out vdd 0 cs_{family}"+_load(req,core_has_rl=True)
    source=f"\nVSRC src 0 DC {_num(cm)} AC 1\nVINPROBE src vin 0"
    ac=[".op",".ac dec 100 1 10G"]
    files={
        "dc_op.sp":_deck("Quiescent point; save actual MOS operating regions",body+source,[".op"]),
        "ac_gain.sp":_deck("Loaded transfer and input port current; external AC source is 1 V",body+source,ac),
        "transient.sp":_deck("Sine input 100 uV peak, 1 MHz, 10 us",body+
            f"\nVSRC src 0 DC {_num(cm)} SIN({_num(cm)} 100u 1meg)\nVINPROBE src vin 0",
            [".op",".tran 5n 10u 0 5n"]),
    }
    if family=="cs":
        files["input_z.sp"]=_deck("Input terminal impedance with normal output load; current enters DUT",body+source,ac)
        files["output_z.sp"]=_deck("Loaded output impedance, input AC grounded; test current enters output",
            body+f"\nVSRC src 0 DC {_num(cm)} AC 0\nVINPROBE src vin 0\nITEST 0 inject DC 0 AC 1\nVOUTPROBE inject out 0",ac)
    info={"stimulus_scope":"COURSE_REFERENCE_SOURCE_CANDIDATE_NOT_ORIGINAL_ADE",
          "dc_v":cm,"ac_peak_v":1,"sine_peak_v":100e-6,"sine_frequency_hz":1e6,
          "ac_frequency_hz":[1,1e10],"ac_points_per_decade":100,"tran_stop_s":10e-6,
          "core_includes_output_resistor":True,"load_ohm":req["load_ohm"],"load_f":req["load_f"],
          "impedance_scope":"TERMINAL_WITH_COUPLING_CAPACITORS_AND_LOAD; OPTIONAL_ADMITTANCE_DEEMBED"}
    return files,info


def _rf_network(req,*,drive):
    v=req["supply_v"]
    return (drive+"\nRPORT src raw 50\nVINPROBE raw pin 0\nCISO pin clk 1u\n"
            f"VBIAS bias 0 {_pos(v)}\nRUP bias clk 100\nRDN clk 0 100")


def _rf_core(req):
    v=req["supply_v"]
    return f"\nVCORE supply 0 {_pos(v)}\nVPROBE supply vdd 0\nXDUT clk out vdd 0 cs_div2"+_load(req)


def rf_dynamic(req):
    f=req["frequency_hz"];_pos(f);_pos(req["load_f"])
    # 0 dBm available power from a Thevenin 50 ohm source. Matched sine
    # amplitude sqrt(2*P*R); open-circuit amplitude is double this.
    amp=2*math.sqrt(2*50*.001)
    body=_include()+"\n"+_rf_network(req,drive=f"VRF src 0 DC 0 SIN(0 {_num(amp)} {_num(f)})")+_rf_core(req)
    return _deck("RF divider at 0 dBm available: measure clk, out and I(VPROBE)",body,[_tran(f)])


def _hold(req,level,prior_cycles=4):
    f=req["frequency_hz"];v=req["supply_v"];_pos(f);_pos(v)
    # Force several clock cycles before holding. This is a distinct rail-held
    # static experiment, not the no-RF matched bias condition.
    period=1/f;edge=period/100
    points=[(0,0.)]
    for n in range(1,2*prior_cycles+1):
        t=n*period/2
        points.extend([(t,points[-1][1]),(t+edge,v if n%2 else 0.)])
    t=(2*prior_cycles+1)*period/2
    if points[-1][1]!=level:
        points.extend([(t,points[-1][1]),(t+edge,level)])
    points.append((16*period,level))
    pwl=" ".join(_num(t)+" "+_num(x) for t,x in points)
    body=_include()+f"\nVCLK clk 0 DC 0 PWL({pwl})"+_rf_core(req)
    return _deck("Rail-held static core only, after explicit switching; no bias resistor power",body,[_tran(f,16)])


def _divider(req):
    f=req["frequency_hz"];v=req["supply_v"];_pos(f);_pos(v);_pos(req["load_f"])
    rf_idle=_include()+"\n"+_rf_network(req,drive="VRF src 0 DC 0")+_rf_core(req)
    match=_rf_network(req,drive="VRF src 0 DC 0 AC 1")
    ac=[".op",".ac dec 100 1 10G"]
    files={
        "rf_dynamic.sp":rf_dynamic(req),
        "rf_idle.sp":_deck("No-RF matched bias state; report saturation/metastability if present",rf_idle,[".op",_tran(f)]),
        "static_hold_low.sp":_hold(req,0.),
        "static_hold_high.sp":_hold(req,v),
        "static_hold_low_odd.sp":_hold(req,0.,3),
        "static_hold_high_odd.sp":_hold(req,v,3),
        "matching_passive.sp":_deck("Unloaded passive matching network DC and AC; no PDK model",match,ac),
        "matching_with_core.sp":_deck("Matching including actual core DC bias and linearized input load",_include()+"\n"+match+_rf_core(req),ac),
    }
    info={"available_power_dbm":0,"source_ohm":50,"source_open_peak_v":2*math.sqrt(.1),
            "coupling_f":1e-6,"bias_resistors_ohm":[100,100],"frequency_hz":f,"load_f":req["load_f"],
            "load_ohm":req["load_ohm"],"core_supply_separate_from_bias":True,
            "rf_waveform_current":"I(VPROBE) positive entering core; omit bias current",
            "static_conditions":["RF_IDLE_MATCHED_BIAS","RAIL_HELD_LOW","RAIL_HELD_HIGH"],
            "rail_held_state_preparation":"ODD_AND_EVEN_PRIOR_CLOCK_COUNTS; VERIFY_ACTUAL_OBSERVED_OUTPUT_STATE",
            "dynamic_power_definition":"REPORT_TOTAL_SWITCHING_MEAN_AND_INCREMENT_VS_EXPLICIT_VALID_STATIC; NO_AUTOMATIC_PASS",
            "max_frequency_scope":"ONE_FREQUENCY_PER_DECK_NOT_MAX_FREQUENCY"}
    return files,info


def _logic(req,family):
    v=req["supply_v"];_pos(v)
    if family=="inv":
        src=f"VIN vin 0 PULSE(0 {_num(v)} 0 10p 10p 0.99n 2n)\nXDUT vin out vdd 0 cs_inv"
    else:
        # Independently driven complementary controls; during OFF the
        # capacitive node is allowed to retain charge, not forced to ground.
        src=(f"VIN vin 0 PULSE(0 {_num(v)} 0 10p 10p 0.99n 2n)\n"
             f"VEN en 0 PULSE(0 {_num(v)} 0.5n 10p 10p 3.99n 8n)\n"
             f"VENB enb 0 PULSE({_num(v)} 0 0.5n 10p 10p 3.99n 8n)\n"
             "XDUT vin en enb out vdd 0 cs_tg")
    body=_include()+f"\nVDD vdd 0 {_num(v)}\n"+src+_load(req,1e-14)
    return {"transient.sp":_deck("Logic transient example with explicit driven stimulus",body,[".tran 2p 24n 0 2p"])},{
       "stimulus_scope":"EXAMPLE_DIGITAL_INPUT_NOT_RF_DIVIDER","load_f":req["load_f"] or 1e-14,
       "load_ohm":req["load_ohm"],"input_period_s":2e-9,"tran_stop_s":24e-9}


def build(core,spec,req,family,destination):
    if family not in FAMILIES:raise ValueError("Unsupported course fixture")
    order=(["vin","en","enb","out","vdd","vss"] if family=="tg" else
           ["clk" if family=="div2" else "vin","out","vdd","vss"])
    if spec.get("port_order")!=order or f".subckt cs_{family} "+" ".join(order) not in core.splitlines():
        raise ValueError("Unexpected confirmed core interface")
    if family in AMP:
        loads=[d for d in spec["devices"] if d["name"].lower()=="rl"]
        if len(loads)!=1 or loads[0]["kind"]!="r" or set(loads[0]["pins"].values())!={"out","vss"} or float(loads[0]["value"])!=req["load_ohm"]:
            raise ValueError("Expected exactly the confirmed internal load resistor")
        files,info=_amp(core,req,family)
    elif family=="div2":files,info=_divider(req)
    else:files,info=_logic(req,family)
    files["core.sp"]=core
    files["models.inc.example"]="* Missing by design: provide actual authorized model/CDF mapping for nmos and pmos.\n* Keep this core frozen. Do not use generic models as PDK evidence.\n"
    dst=Path(destination);dst.mkdir(parents=True,exist_ok=False)
    for k,s in files.items():(dst/k).write_bytes(s.encode("utf-8"))
    manifest={"status":"TEMPLATES_PREPARED_NOT_SIMULATED","family":family,"core_sha256":hashlib.sha256(core.encode()).hexdigest(),
              "port_order":order,"supply_v":req["supply_v"],"actual_pdk":"NOT_RUN","native_virtuoso":"NOT_RUN",
              "native_source_verified":False,"signoff":"NOT_RUN","required_missing_files":["models.inc"],
              "settings":info,"mos_instances":[d["name"] for d in spec["devices"] if d["kind"] in ("nmos","pmos")],"files":{k:hashlib.sha256(s.encode()).hexdigest() for k,s in files.items()}}
    (dst/"bench_manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    (dst/"README.md").write_text(_README+"\n",encoding="utf-8")
    return manifest,{f"course_bench_{k}":str(dst/k) for k in (*files,"bench_manifest.json","README.md")}


_README = """# Independent course test benches (new candidate; not actual PDK results)

The exact core.sp is preserved. Supply models.inc with an authorized model
mapping in a new work copy; native Spectre syntax/CDF/parameters must be verified
separately. Only matching_passive.sp is model-independent. No simulation is
automatically executed. Do not substitute these decks for a historical
successful Virtuoso circuit or its test conditions.

EXP1: verify device on/saturation and all DC nodes in dc_op.sp; use 1 MHz / 100
uV peak sine and AC 1 V reference, with the coupling capacitors and the internal
5k load intact in course examples. AC 1 Hz–10 GHz, sampling denser than the
reference setup. Single-ended gain is Vout/Vin at the actual DUT ports.
Export freq_hz,vin_re_v,vin_im_v,out_re_v,out_im_v for gain;
for input_z export freq_hz,v_re_v,v_im_v,i_re_a,i_im_a using V(vin), I(VINPROBE)
(positive INTO DUT). For output_z use V(out) and I(VOUTPROBE) positive from
ground into output. Input AC is zero, DC bias unchanged, RL stays connected.
Loaded impedance and load-deembedded impedance are distinct; optional
deembedding subtracts the known parallel load admittance, NOT resistance.
Keep coupling capacitors; don't claim intrinsic transistor impedance.
For transient export time_s,vin_v,vout_v. Use cmos_amplifier_measure.
Record actual simulator region flags, not a fixed theoretical VTH. For op CSV
export device,id_a,vgs_v,vds_v,vdsat_v,on_sat (0/1 native on AND saturation
flag), with exact mos_instances from bench_manifest.json; use analysis="op"
and expected_mos=that list. This checks coverage/consistency, not provenance.

EXP3: inverter and TG have explicit logic transient test decks. TG control
and complement switch together; off-state output may retain charge. RF inputs
use 0 dBm available into 50 ohm, not 0 dBm voltage amplitude; the open-source
sine is ~0.632 V peak, nominal matched peak ~0.316 V. 100-ohm bias pair, 1 uF
example DC isolation, separate bias/core supplies, core output capacitor 10 fF
for the course. I(VPROBE) positive into the core; bias current excluded.
Export actual CLK at DUT, OUT, I(VPROBE): time_s,vin_v,vout_v,icore_a.
Use cmos_divider_measure after startup; a single sweep point isn't a proven
maximum frequency. Explicitly compare both T_out/12 and T_in/12; report which
period the course applies. Distinguish RF-idle at biased CLK from static
rail-held after toggling. Odd/even prior clock counts are separate decks;
record the actual stored output state, do not infer it from clock count. If either is unsettled/metastable don't count
it as valid static. Record both total mean power during switching and
increment relative to a named, valid static condition, never conflate them.
Use cmos_divider_power_compare. Same core, PDK, supply, load and post/pre
conditions must be verified independently. No DRC/LVS/PEX or max-frequency
sign-off is implied. For matching network impedance, export the same complex
impedance CSV using V(pin) and I(VINPROBE), not the source series resistance;
matching_passive excludes DUT and matching_with_core includes its actual
linearized input loading. No automatic test-bench replacement in original OA.
"""


def divider_fixture_view(core,manifest,destination):
    """Verified passive/bias network around an immutable flat divider child.

    Source/rail ports are after external ideal measurement probes; the
    separately generated RF deck includes those probes explicitly. Existing
    auto-derived CLKBUF/DFF/INV/TG hierarchy is delivered separately and
    remains untouched.
    """
    from . import hierarchical_draw as H
    if manifest["family"]!="div2" or hashlib.sha256(core.encode()).hexdigest()!=manifest["core_sha256"]:
        raise ValueError("Confirmed divider core changed")
    req=manifest["settings"];top="rf_divider_fixture"
    ports={"inputs":["src"],"outputs":["out"],"power":["bias","vdd"],"ground":["vss"]}
    rows=[f".subckt {top} src out bias vdd vss","RPORT src raw 50","CISO raw clk 1u",
          "RUP bias clk 100","RDN clk vss 100","XDUT clk out vdd vss cs_div2",
          "CL out vss "+_pos(req["load_f"])]
    if req["load_ohm"] is not None:rows.append("RL out vss "+_pos(req["load_ohm"]))
    rows.extend([f".ends {top}",".end"])
    netlist=core+"\n".join(rows)+"\n"
    dirs={"cs_div2":{"clk":"I","out":"O","vdd":"B","vss":"B"},
          top:{"src":"I","out":"O","bias":"B","vdd":"B","vss":"B"}}
    args={"netlist":netlist,"model_types":{"nmos":"nmos","pmos":"pmos"},"ports":ports,"top":top,"port_directions":dirs}
    frozen=H.prepare(**args)
    result=H.build(**args,expected_source_sha256=frozen["source_sha256"],destination=destination)
    output={"scope":"PASSIVE_RF_NETWORK_AND_DIVIDER_CHILD_EXTERNAL_SOURCES_AND_IDEAL_PROBES",
            "core_sha256":manifest["core_sha256"],"hierarchy_source_sha256":frozen["source_sha256"],
            "native_xschem_hierarchy":result["native_xschem_hierarchy"]["comparison"],
            "expanded_readback":result["expanded_preview"]["verification"]["xschem_netlist"],
            "top_template":result["cell_views"][top]["template"],
            "source_terminals":result["cell_views"][top]["source_terminals"],
            "native_virtuoso":"NOT_RUN",
            "note":"External source/bias/supply and zero-drop measurement probes are in RF SPICE deck. This is the exact passive-network fixture graph, not a simulation."}
    root=Path(destination)
    (root/"fixture_view.json").write_text(json.dumps(output,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    return output,{str(p.relative_to(root)):str(p) for p in root.rglob("*") if p.is_file()}
