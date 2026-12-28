"""Requirement-driven CMOS synthesis. No GUI, coordinates or source files required."""
from __future__ import annotations

import math
import re
from . import optimize as OP, stage_diagnostics
from .units import parse_value

AMPLIFIERS = ("cs","sf","cg","cascode")
ANALOG = AMPLIFIERS + ("miller",)
DIGITAL = ("inv","tg","dff","div2","nand2","nor2")
TITLES = dict(cs="共源放大器",sf="源极跟随器",cg="共栅放大器",cascode="共源共栅放大器",
              miller="两级 Miller 运放",inv="CMOS 反相器",tg="互补传输门",
              dff="下降沿 D 触发器",div2="下降沿二分频器",nand2="二输入与非门",nor2="二输入或非门",
              custom="自定义电路")
RULES = (
    ("div2",r"二分频|2\s*分频|÷\s*2|divide[- ]by[- ]2|div2|exp\s*3|实验[三3]"),
    ("dff",r"d\s*触发器|dff|d.flip.flop"),
    ("miller",r"运放|运算放大|miller|米勒|op[- ]?amp|exp\s*2|实验[二2]"),
    ("cascode",r"cascode|共源[级\-、 ]*共栅|级联共源"),
    ("sf",r"跟随器|共漏|source follower|\bsf\b"),
    ("cg",r"共栅|common.gate|\bcg\b"),
    ("cs",r"共源|common.source|\bcs\b"),
    ("nand2",r"与非门|nand"),("nor2",r"或非门|nor\b"),
    ("tg",r"传输门|transmission gate|\btg\b"),
    ("inv",r"反相器|非门|inverter|\binv\b"),
    ("amplifier",r"放大器|amplifier"),
)
NUM = r"(?:\d+(?:\.\d*)?|\.\d+)"
REL = r"\s*(?:为|约|:|：|=|>=|≥|≤|<=|>|<|至少|不低于|大于|不超过|小于|高于|不小于|低于)?\s*"


def quantity(text, unit):
    suffix = text.replace(" ","").replace("Ω","ohm").lower()
    if unit and suffix.endswith(unit):
        suffix = suffix[:-len(unit)]
    if suffix.endswith("m") and unit in ("hz","ohm"):
        suffix = suffix[:-1]+"meg"
    return float(parse_value(suffix))


def requirements(request, family="auto", supply_v=None, load_ohm=None, load_f=None,
                 goals=None, frequency_hz=None, model_card="smic018_typ", miller_sizing="standard"):
    if not isinstance(request,str) or not request.strip():
        raise ValueError("需要设计要求")
    request=request.strip()
    if family=="auto" and re.search("折叠|全差分|三极管|多级运放|三段|三级|滤波|振荡|带隙|锁相|跨阻|整流|比较器|LDO|folded|differential.output|oscillator|施密特|施密特触发器|schmitt|轨到轨|差分放大器|差动放大器|差分对|推挽|运放跟随器|电压跟随器",request,re.I):
        raise ValueError("此拓扑需走聊天自定义设计，请让助手内部生成并核对候选电路")
    if family=="auto" and re.search(r"(?:共源|共栅|跟随器).{0,4}(?:和|与|、|以及|分别).{0,4}(?:共源|共栅|跟随器)",request):
        raise ValueError("发现多个拓扑，请由助手拆成多次设计")
    if family=="auto":
        family=next((f for f,r in RULES if re.search(r,request,re.I)),"")
    if family not in (*TITLES,"amplifier"):
        raise ValueError("没有合适的内置电路，助手应根据要求内部拟定候选电路并走 custom 复核")
    if model_card not in ("smic018_typ","smic018_tt"):
        raise ValueError("model_card 必须是内置 smic018_typ 或已归档 smic018_tt")
    if model_card != "smic018_typ" and family not in (*ANALOG,"amplifier"):
        raise ValueError("仅模拟候选可选择一级工艺卡")
    if miller_sizing not in ("standard","extended") or (miller_sizing!="standard" and family!="miller"):
        raise ValueError("miller_sizing=extended 仅适用于新建 Miller 运放")
    if family=="miller" and re.search("单级|一级运放|三级|折叠|全差分|轨到轨|rail.to.rail",request,re.I):
        raise ValueError("该要求不属于内置单端两级 Miller 拓扑")
    if family in ("div2","dff") and re.search("上升沿|positive.edge|rising.edge",request,re.I):
        raise ValueError("此模板为下降沿，不能替代指定的正沿电路")
    if family in ("nand2","nor2") and re.search("三输入|四输入|[3-9]输入|[3-9].?input",request,re.I):
        raise ValueError("此模板仅支持二输入")
    if family=="div2" and re.search(r"(?<![\d.])(?:[3-9]|\d{2,})\s*分频|[三四五六七八九十]分频",request):
        raise ValueError("二分频模板不能产生其他分频比")
    def take(exp,unit,override,default):
        m=re.search(exp,request,re.I)
        v=override if override is not None else quantity(m[1],unit) if m else default
        if v is not None and (isinstance(v,bool) or not math.isfinite(v) or v<=0):
            raise ValueError("电源、负载和频率应为正的有限数")
        return v
    # Do not take an ICMR endpoint or a bias as the supply voltage.
    tagged=r"(?:供电(?:电压)?|电源(?:电压)?|VDD|supply)"+REL+r"("+NUM+r")\s*V(?![a-z])"
    if supply_v is None and not re.search(tagged,request,re.I):
        bare=re.sub(r"(?:ICMR|输入共模(?:电压)?范围|偏置|偏压|输入电压|输出电压)[^，,。；;]*","",request,flags=re.I)
        volts=re.findall(r"(?<![0-9.])("+NUM+r")\s*V(?![a-z])",bare,re.I)
        if len(set(volts))>1:raise ValueError("多个电压，请标明电源电压")
        if volts:supply_v=float(volts[0])
    if re.search(r"(?:^|[，, ：:=]|电源|供电|负载)[-−]\s*"+NUM+r"\s*(?:V|[kM]?Ω|[pfnµu]F)",request,re.I):
        raise ValueError("暂不支持负电源或负负载")
    vdd=take(tagged,"v",supply_v,1.8)
    rl=take(r"("+NUM+r"\s*(?:meg|k|M)?)\s*(?:Ω|ohm|欧)","ohm",load_ohm,
            5000 if family in (*AMPLIFIERS,"amplifier") else None)
    cl=take(r"("+NUM+r"\s*[pfnµu]F)","f",load_f,1e-12 if family=="miller" else
            1e-14 if family in ("inv","div2","dff","nand2","nor2") else None)
    if family=="div2" and re.search(r"(?<![.0-9])(?:[1-9][0-9]*|0?[.][0-9]*[1-9][0-9]*)\s*dBm",request,re.I):
        raise ValueError("此 RF 测试台目前仅提供 0 dBm")
    if family=="div2" and load_ohm is None and rl==50:
        rl=None  # RF port source resistance
    freq=take(r"("+NUM+r"\s*[kMG]?Hz)","hz",frequency_hz,2.8e9) if family=="div2" else None
    inferred={}
    def infer(key,pattern,unit="",op="min",factor=1):
        m=re.search(pattern,request,re.I)
        if not m:return
        val=quantity(m[1],unit)*factor
        if re.search(r"≤|<|低于(?!.*不低于)|不超过|小于",m[0]) and not re.search("不低于|不小于",m[0]):
            op="max"
        if re.search("至少|大于|高于|不低于|≥|>",m[0]):op="min"
        if re.search(r"(?<![<>=])[<>](?!=)|(?<!不)[大小]于|(?<!不)[高低]于",m[0]):
            val=math.nextafter(val, math.inf if op=="min" else -math.inf)
        inferred[key]={"op":op,"value":val}
    gain="gain_db" if family=="miller" else "ac_gain_db"
    infer(gain,r"(?:增益|gain)?"+REL+"("+NUM+r")\s*dB(?!m)")
    infer("pm_deg",r"(?:相位裕[量度]|PM|phase margin)"+REL+"("+NUM+r")")
    infer("power_uw",r"(?:功耗|power)"+REL+"("+NUM+r"\s*[munµμ]?W)","w","max",1e6)
    infer("unity_cross_hz",r"(?:GBW|UGB|单位增益带宽|增益带宽积)"+REL+"("+NUM+r"\s*[kMG]?Hz)","hz")
    infer("open_bw_hz",r"(?:3\s*dB\s*带宽|开环带宽)"+REL+"("+NUM+r"\s*[kMG]?Hz)","hz")
    if re.search(r"[-−]?3\s*dB\s*带宽",request,re.I) and re.search(r"(?<!\d)3\s*dB",request,re.I):
        inferred.pop(gain,None)
        infer(gain,r"(?:增益|gain)"+REL+"("+NUM+r")\s*dB(?!m)")
    for key,word,unit in [("unity_cross_hz","GBW|UGB|单位增益带宽|增益带宽积","[kMG]?Hz"),("pm_deg","PM|相位裕[量度]","°|度")]:
        match=re.search(r"(?:"+word+")"+REL+"("+NUM+r")\s*("+unit+r")?\s*(?:~|～|至|–|-)\s*("+NUM+r")\s*("+unit+")",request,re.I)
        if match:
            hz=key.endswith("_hz")
            limits=[quantity(match[1]+(match[2] or match[4]),"hz"),quantity(match[3]+match[4],"hz")] if hz else [float(match[1]),float(match[3])]
            inferred[key]=dict(op="range",lo=limits[0],hi=limits[1])
    cm=re.search(r"(?:ICMR|输入共模(?:电压)?范围)"+REL+"("+NUM+r")\s*V?\s*(?:~|～|至|–|-)\s*("+NUM+r")\s*V",request,re.I)
    if cm:
        inferred["icmr_lo_v"]=dict(op="max",value=float(cm[1]))
        inferred["icmr_hi_v"]=dict(op="min",value=float(cm[2]))
    if family=="miller" and re.search("实验[二2]|exp *2",request,re.I):
        defaults={"gain_db":54.01,"open_bw_hz":1.2e6,"pm_deg":45,"unity_cross_hz":dict(op="range",lo=6e8,hi=1e9),
                  "icmr_lo_v":dict(op="max",value=.7),"icmr_hi_v":1.5}
        inferred={**defaults,**inferred}
    inferred.update(goals or {})
    if family=="custom":inferred=dict(goals or {})
    if not inferred and family in ANALOG+("amplifier",):
        inferred=({"gain_db":54,"pm_deg":45} if family=="miller" else
                  {"ac_gain_db":-3 if family=="sf" else 16.01})
    return dict(request=request,family=family,supply_v=vdd,load_ohm=rl,load_f=cl,
                frequency_hz=freq,model_card=model_card,miller_sizing=miller_sizing,goals=OP._parse_goals(inferred))


def template(family, req):
    """Assemble an explicit four-terminal core and a separate test fixture."""
    core,bench,params=[],[],{}
    v=req["supply_v"]
    inputs,outputs=["vin"],["out"]
    def var(name,value,lo,hi,unit):
        params[name]=(value,lo,hi,unit)
        return "{"+name+"}"
    def mos(name,term,kind,w,l="180n"):
        core.append(f"M{name} {term} {kind} W={w} L={l}")
    def inv(k,a,y,wp="4u",wn="2u"):
        mos(k+"P",f"{y} {a} vdd vdd","PMOS",wp)
        mos(k+"N",f"{y} {a} 0 0","NMOS",wn)
    def tg(k,a,y,en,enb):
        mos(k+"P",f"{y} {enb} {a} vdd","PMOS","8u")
        mos(k+"N",f"{y} {en} {a} 0","NMOS","4u")
    if family in AMPLIFIERS:
        w=var("width",50e-6,8e-6,150e-6,"m")
        rg=var("rbot",dict(cs=500e3,cg=950e3,sf=2e6,cascode=500e3)[family],300e3,3e6,"ohm")
        core += ["RG1 vdd vg 1meg",f"RG2 vg 0 {rg}"]
        src="vs" if family in ("cg","sf") else "0"
        drain=dict(sf="vdd",cascode="vx").get(family,"vd")
        mos("1",f"{drain} vg {src} 0","NMOS",w)
        if family=="cascode":
            mos("2","vd vb vx 0","NMOS",w)
            core+=["RB1 vdd vb 800k","RB2 vb 0 1meg"]
        if family!="sf":
            core.append("RD vdd vd "+var("rd",900,200,5000,"ohm"))
        if src=="vs":
            core.append("RS vs 0 "+var("rs",500,100,2000,"ohm"))
        core+=["C1 vin "+("vs" if family=="cg" else "vg")+" 1u",
               "C2 "+("vs" if family=="sf" else "vd")+" out 1u",f"RL out 0 {req['load_ohm']:.15g}"]
    elif family=="miller":
        inputs=["vinp","vinn","vb"]
        if req.get("miller_sizing")=="extended":
            # New screening seed from measured first-order search. Equivalent
            # electrical widths only; finger decomposition requires actual CDF.
            # The bias mirror and output sink lengths are independently movable
            # to control headroom and first-order output conductance.
            win=var("win",12.1e-6,10e-6,350e-6,"m")
            wm=var("wm",4.85e-6,4e-6,250e-6,"m")
            wo=var("wo",229e-6,20e-6,700e-6,"m")
            sink=var("wsink",556e-6,10e-6,650e-6,"m")
            wref=var("wref",151.5e-6,20e-6,350e-6,"m")
            wtail=var("wtail",150e-6,10e-6,250e-6,"m")
            lb=var("lb",460e-9,180e-9,1e-6,"m")
            ls=var("ls",240e-9,180e-9,1e-6,"m")
            ldiff="180n"
            rz=var("rz",224,10,1000,"ohm")
            cc=var("cc",.275e-12,.1e-12,4e-12,"F")
            ib=var("ib",356e-6,300e-6,400e-6,"A")
        else:
            win=var("win",124e-6,8e-6,160e-6,"m")
            wm=var("wm",64e-6,15e-6,250e-6,"m")
            wo=var("wo",200e-6,50e-6,700e-6,"m")
            sink=var("wsink",160e-6,40e-6,500e-6,"m")
            wref,wtail,lb,ls,ldiff="40u","80u","1u","1u","360n"
            rz=var("rz",230,10,1000,"ohm")
            cc=var("cc",1.5e-12,.25e-12,6e-12,"F")
            ib=var("ib",315e-6,300e-6,400e-6,"A")
        mos("1","vb vb 0 0","NMOS",wref,lb)
        mos("2","tail vb 0 0","NMOS",wtail,lb)
        mos("3","n1 vinn tail 0","NMOS",win,ldiff)
        mos("4","n2 vinp tail 0","NMOS",win,ldiff)
        mos("5","n1 n1 vdd vdd","PMOS",wm,ldiff)
        mos("6","n2 n1 vdd vdd","PMOS",wm,ldiff)
        mos("7","out n2 vdd vdd","PMOS",wo,ldiff)
        mos("8","out vb 0 0","NMOS",sink,ls)
        core+=["RZ n2 nm "+rz,"CC nm out "+cc]
        bench.append("IBIAS vdd vb "+ib)
    elif family=="inv":
        inv("0","vin","out","2u","1u")
    elif family=="tg":
        inputs=["vin","en","enb"]
        tg("0","vin","out","en","enb")
    elif family in ("nor2","nand2"):
        inputs=["a","b"]
        for i,a in enumerate(inputs):
            for k,rail,w in (("PMOS","vdd","4u"),("NMOS","0","2u")):
                series = (k=="NMOS") == (family=="nand2")
                dst="mid" if series and i else "out"
                src="mid" if series and not i else rail
                mos(str(i)+k[0],f"{dst} {a} {src} {rail}",k,w)
    elif family in ("dff","div2"):
        inputs,outputs=["d","ck","ckn"],["out","qb"]
        if family=="div2":
            inputs,outputs=["clk"],["out"]
            for i,(a,y) in enumerate(zip(["clk","c1","c2","ckn"],["c1","c2","ckn","ck"])):
                inv("C"+str(i+1),a,y,"12u" if i<2 else "24u","4u" if i<2 else "8u")
        tg("T1","d" if family=="dff" else "qb","xm","ck","ckn")
        inv("I1","xm","qmb")
        inv("I2","qmb","qm")
        tg("T2","qm","xm","ckn","ck")
        tg("T3","qm","xs","ckn","ck")
        inv("I3","xs","qb")
        inv("I4","qb","out")
        tg("T4","out","xs","ck","ckn")
    else:
        raise ValueError("Unknown topology")
    bench.append(f"VDD vdd 0 {v:.15g}")
    srcs=[]
    for i,n in enumerate(inputs):
        if n=="vb":continue
        srcs.append("VIN"+str(i))
        dc=v/2 if family in ("miller","div2","inv") else 0
        bench.append(f"{srcs[-1]} {n} 0 {dc:.15g} AC=1")
    if req["load_f"] is not None:
        bench.append(f"CL {outputs[0]} 0 {req['load_f']:.15g}")
    if req["load_ohm"] is not None and family not in AMPLIFIERS:
        bench.append(f"RL {outputs[0]} 0 {req['load_ohm']:.15g}")
    ports=dict(inputs=inputs,outputs=outputs,power=["vdd"],ground=["0"])
    def deck(values):
        p=[f".param {n}={values.get(n,start):.17g} tune min={lo:.17g} max={hi:.17g} unit={unit}"
           for n,(start,lo,hi,unit) in params.items()]
        return "\n".join(["* CMOS Studio / "+family+" / first-order design",".process "+req.get("model_card","smic018_typ"),
                          *p,"* DUT",*core,"* FIXTURE",*bench,".in "+" ".join(srcs),
                          ".out "+" ".join(outputs),".end",""])
    return deck,ports,core


def checked_core(nl, proc, ports, core):
    """Re-read the actual netlist. Match kind, pin count/order, bulk and net identity."""
    if nl.skipped or nl.warnings:
        raise ValueError(f"Unparsed input: {nl.skipped or nl.warnings}")
    circuit=nl.resolve({},proc)
    entries={m.name:(m.type,dict(d=m.d,g=m.g,s=m.s,b=m.b),
                     dict(w=m.w,l=m.l,nf=m.nf,m=m.m)) for m in circuit.moses}
    for e in circuit.elems:
        entries[e.name]=(e.kind.lower(),dict(zip(("a","b"),e.nodes)),{"value":e.value} if e.kind in ("R","L","C") else {"dc":e.dc})
    if len(entries)!=len(nl.elems) or len({k.lower() for k in entries})!=len(entries):
        raise ValueError("Duplicate device name")
    ds=[]
    for line in core:
        t=line.split()
        k=t[0][0].lower()
        if k not in "mrclvi":raise ValueError("Only four-terminal MOS and R/C/L/V/I are accepted")
        roles="dgsb" if k=="m" else "ab"
        if len(t)<len(roles)+2:raise ValueError("Incomplete pin list")
        expected=dict(zip(roles,[n.lower() for n in t[1:1+len(roles)]]))
        kind,pins,values=entries[t[0]]
        if expected!=pins or kind!=(t[5].lower() if k=="m" else k):
            raise ValueError("Pin or model mismatch: "+t[0])
        if not all(math.isfinite(x) for x in values.values()):
            raise ValueError("Nonfinite device value")
        if k=="m":
            if values["w"]<=0 or values["l"]<=0:raise ValueError("MOS W/L must be positive")
            rail="power" if kind=="pmos" else "ground"
            if pins["b"] not in ports[rail] or pins["s"]==pins["d"]:
                raise ValueError("Bulk or channel mismatch: "+t[0])
        elif pins["a"]==pins["b"] or (k in "rcl" and values["value"]<=0):
            raise ValueError("Invalid two-terminal device: "+t[0])
        ds.append(dict(name=t[0],kind=kind,pins=pins,reference_params=values))
    if not ds or len({d["name"] for d in ds})!=len(ds):
        raise ValueError("Empty or ambiguous core")
    report=stage_diagnostics.diagnose(ds,ports)
    if report["warnings"]:
        raise ValueError("Netlist review failed: "+str(report["findings"]))
    nodes=set().union(*(set(d["pins"].values()) for d in ds))
    boundary=sum(ports.values(),[])
    if not set(boundary)<=nodes or len(set(boundary))!=len(boundary):
        raise ValueError("Missing or aliased ports")
    # Require an input-to-output path through device terminals without
    # allowing common rails or MOS bulk to stand in for signal propagation.
    reach=set(ports["inputs"])
    no_signal=set(ports["power"]+ports["ground"])
    for _ in ds:
        for d in ds:
            pins=set(d["pins"].values())-no_signal
            if pins & reach:reach.update(pins)
    if nodes-no_signal-reach or not set(ports["outputs"])<=reach:
        raise ValueError("Disconnected signal network")
    return dict(devices=ds,ports=ports,stages=[dict(id="DUT",devices=[d["name"] for d in ds],
                inputs=ports["inputs"],outputs=ports["outputs"])])


def partition(spec,family):
    if family not in ("div2","dff"):
        return
    def stage(name,indices,inputs,outputs):
        return dict(id=name,devices=[spec["devices"][i]["name"] for i in indices],
                    inputs=inputs,outputs=outputs)
    offset=8 if family=="div2" else 0
    spec["stages"]=([stage("clock",range(8),["clk"],["ck","ckn"])] if offset else [])+[
        stage("master",range(offset,offset+8),["qb" if offset else "d","ck","ckn"],["qm"]),
        stage("slave",range(offset+8,offset+16),["qm","ck","ckn"],["qb","out"])]


def switch_check(spec,family):
    """Ideal switches, no timing model. Exercise both possible initial latch states."""
    devices=spec["devices"]
    def step(stimulus,stored):
        known={"vdd":1,"0":0,**stimulus}
        for _ in range(24):
            previous=dict(known)
            for d in devices:
                p=d["pins"]
                gate=known.get(p["g"],stored.get(p["g"]))
                if gate is None or gate!=int(d["kind"]=="nmos"):continue
                for a,b in [("s","d"),("d","s")]:
                    if p[a] in known:
                        if p[b] in known and known[p[b]]!=known[p[a]]:
                            raise ValueError("Opposing logic drivers")
                        known[p[b]]=known[p[a]]
            if previous==known:break
        return known
    if family in ("inv","nand2","nor2","tg"):
        cases=0
        for a in (0,1):
            for b in (0,1):
                stimulus={"inv":{"vin":a},"tg":{"vin":a,"en":b,"enb":1-b},
                          "nand2":{"a":a,"b":b},"nor2":{"a":a,"b":b}}[family]
                expected={"inv":1-a,"tg":a if b else None,"nand2":1-a*b,"nor2":int(not (a or b))}[family]
                if step(stimulus,{}).get("out")!=expected:raise ValueError("Truth table mismatch")
                cases+=1
        return {"kind":"ideal_switch_truth_table","cases":cases}
    # A transparent latch propagates forward. Its closed counterpart uses
    # the previous output as the held value during the stable half cycle.
    seq=[]
    for initial in (0,1):
        q=initial
        for d in (0,1,1,0,0,1,0,1):
            new=d if family=="dff" else 1-q
            hi={"ck":1,"ckn":0,"out":q}
            lo={"ck":0,"ckn":1,"qm":new}
            if family=="div2":
                hi.update(clk=1)
                lo.update(clk=0)
            else:
                hi.update(d=d)
                lo.update(d=1-d)
            top=step(hi,{})
            bot=step(lo,{})
            if top.get("qm")!=new or top.get("qb")!=1-q or bot.get("out")!=new or bot.get("qb")!=1-new:
                raise ValueError("Master/slave polarity or feedback mismatch")
            seq.append(new)
            q=new
    return dict(kind="ideal_switch_half_cycles",falling_edges=16,outputs=seq,transient="NOT_RUN")
