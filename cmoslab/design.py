"""Synthesize, check, size, independently read back, then render and publish."""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
import subprocess
import tempfile
from html import escape

from . import api, metrics as MT, netlist as N, optimize as OP, stage_render, confirmed_draw
from .synthesis import (requirements, template, checked_core, partition, switch_check, TITLES,
                        ANALOG, DIGITAL)
from .tuning import sanitize
from .units import eng


def _custom(candidate):
    if not isinstance(candidate,dict) or set(candidate)!={"ports","lines"}:
        raise ValueError("custom needs assistant-generated ports and lines")
    core,ports=candidate["lines"],candidate["ports"]
    if not isinstance(ports,dict) or any(not isinstance(v,list) or any(not isinstance(n,str) or not re.fullmatch(r"[a-z0-9_]+",n) for n in v) for v in ports.values()):
        raise ValueError("Expected lowercase alphanumeric port lists")
    if set(ports)!={"inputs","outputs","power","ground"} or not ports["inputs"] or not ports["outputs"]:
        raise ValueError("Missing interface")
    if not isinstance(core,list) or not 1<=len(core)<=80:
        raise ValueError("Expected 1–80 flat devices")
    for line in core:
        if not isinstance(line,str) or not re.fullmatch(r"[MRCLVI][A-Za-z0-9_ .+=-]{1,240}",line):
            raise ValueError("Only scalar SPICE devices, no directives or continuation lines")
        words=line.split()
        if words[0].startswith("M"):
            if len(words)!=8 or not words[6].lower().startswith("w=") or not words[7].lower().startswith("l="):
                raise ValueError("Use Mname D G S B NMOS|PMOS W=... L=...")
        elif len(words)!=4:
            raise ValueError("Use name plus minus value")
    return lambda values:"\n".join(["* assistant candidate",".process smic018_typ",*core,
            ".out "+" ".join(ports["outputs"]),".end",""]),ports,core


def score(result,goals,*,require_follower=False):
    measured={}
    for k,g in goals.items():
        value=MT.metric_in(result.metrics,k) if result.ok else None
        if require_follower and k in ("icmr_lo_v","icmr_hi_v") and result.swing.get("icmr_mode")!="unity_follower":
            value=None
        ok,gap=MT.goal_residual(k,value,g["op"],MT.goal_target(g))
        measured[k]=dict(value=value,met=bool(ok),gap=gap)
    failed=[d["name"] for d in result.devices if d["region"]!="saturation" or d["sat_margin_mv"]<0]
    reason=OP.infeasible_reason(result,{d["name"].lower():d["id"] for d in result.devices})
    return dict(metrics=measured,converged=bool(result.ok),outside_saturation=failed,
                operating_point_ok=bool(result.ok and result.devices and not failed and not reason),
                reason=reason, icmr={k:v for k,v in result.swing.items() if k.startswith("icmr_")},
                margin_min_mv=result.metrics.get("margin_min_mv"),
                power_uw=result.metrics.get("power_uw"))


def rank(check):
    rows=check["metrics"].values()
    return (not check["operating_point_ok"],sum(not t["met"] for t in rows),
            sum(t["gap"]**2 for t in rows),check["power_uw"] if check["power_uw"] is not None else math.inf)


def _proposal_rank(point,goals):
    """Rank only actual measured scan/accepted LM points for the shortlist."""
    rows=[MT.goal_residual(k,point["metrics"].get(k),g["op"],MT.goal_target(g))
          for k,g in goals.items()]
    return (not point.get("feasible",False),sum(not ok for ok,_ in rows),
            sum(gap**2 for _,gap in rows),point.get("F",math.inf))


def _select_serialized(deck,family,proc,ports,core,goals,opt,events,secondary=None):
    """Keep the baseline; re-read a bounded shortlist, not a proxy score.

    The optimizer's weighted residual is useful for search, but not equivalent
    to fulfilling the most hard requirements. Fast scan estimates only nominate
    candidates; all shortlisted exact decks receive the same full analysis.
    """
    initial=[("initial",{}),("optimizer_final",opt.all_values)]
    seen=set()
    candidates=initial+[(stage,point["values"]) for stage,point in
        sorted(events,key=lambda p:_proposal_rank(p[1],goals))]
    verified=[]
    for label,values in candidates:
        candidate_text=deck(values)
        if candidate_text in seen:continue
        seen.add(candidate_text)
        if len(verified)>=10:break
        nl=N.parse(candidate_text,family)
        checked_core(nl,proc,ports,core)
        result=MT.analyze(nl,{},proc)
        check=score(result,goals,require_follower=family=="miller")
        if secondary is not None and rank(check)[:2]==(False,0):
            try:
                check["secondary_screen"]=score(MT.analyze(nl,{},secondary),goals,require_follower=True)
            except (KeyError,ValueError,ArithmeticError,OSError) as exc:
                check["secondary_error"]=str(exc)[:300]
        verified.append((label,values,check))
    def compare(item):
        primary=rank(item[2])
        cross=item[2].get("secondary_screen")
        # Primary requirements take precedence; when several points satisfy
        # all of them, avoid picking a cross-card failure simply to save power.
        return (*primary[:3],*(rank(cross)[:3] if cross else (True,len(goals),math.inf)),primary[3])
    winner=min(verified,key=compare)
    return winner, [dict(source=label,values=values,check=check)
                    for label,values,check in verified]


def _candidate(req,family,search,n_scan,candidate,values=None):
    deck,ports,core=_custom(candidate) if family=="custom" else template(family,req)
    nl=N.parse(deck({}),family)
    try:
        proc=nl.resolve_process()
    except KeyError as exc:
        raise ValueError("缺少明确选择的模型卡；未自动回退： "+str(exc)) from exc
    if values is not None:
        if (family not in ANALOG or search!="off" or not isinstance(values,dict)
                or set(values)!=set(nl.variables)):
            raise ValueError("回填需要指定模拟电路的全部参数，并关闭自动优化")
        for name,v in values.items():
            var=nl.variables[name]
            if type(v) not in (int,float) or not math.isfinite(v) or not var.lo<=v<=var.hi:
                raise ValueError("参数不在设计范围内 "+name)
    spec=checked_core(nl,proc,ports,core)
    check={"scope":"connections_only"}
    baseline=history=None
    if family in ANALOG:
        goals=req["goals"]
        secondary=None
        secondary_error=""
        other=None
        if family=="miller" and req.get("miller_sizing")=="extended":
            from .process import load
            other="smic018_tt" if req.get("model_card")=="smic018_typ" else "smic018_typ"
            try:secondary=load(other)
            except (KeyError,ValueError,OSError) as exc:secondary_error=str(exc)[:300]
        before=MT.analyze(nl,{},proc)
        baseline=score(before,goals,require_follower=family=="miller")
        choice=values or {}
        if search!="off":
            events=[]
            def on_event(stage,point):
                if stage in ("scan","lm") and point.get("ok") and point.get("feasible"):
                    events.append((stage,point))
            opt=OP.optimize(nl,goals=goals,process=proc,search=search,n_scan=n_scan,
                            n_seeds=2,max_iter=7,time_budget=18,on_event=on_event)
            (label,choice,_),verified=_select_serialized(deck,family,proc,ports,core,goals,opt,events,secondary=secondary)
            history=dict(search=search,selected="optimized" if choice else "initial",
                         selected_source=label,verified_candidates=verified,
                         scan=opt.scan_stats,trace=opt.trace)
        # Re-evaluate the *serialized* deck. An optimizer point never certifies a file.
        nl=N.parse(deck(choice),family)
        spec=checked_core(nl,proc,ports,core)
        result=MT.analyze(nl,{},proc)
        check=score(result,goals,require_follower=family=="miller")
        if not result.ok:raise ValueError("DC solution failed, no design released")
        check["scope"]="first_order_model"
        check["model_card"]={"name":proc.name,"source":proc.source,"title":proc.title}
        check["sizing_profile"]=req.get("miller_sizing","standard") if family=="miller" else "standard"
        check["weak_inversion_sensitive_devices"]=[d["name"] for d in result.devices if 0<d["vov"]<.1]
        check["status"]="MODEL_TARGETS_MET" if rank(check)[:2]==(False,0) else "CANDIDATE_UNMET"
        if other is not None:
            # Evaluate exactly the chosen electrical deck, not a separately
            # re-tuned candidate. Model disagreement must remain visible.
            if secondary is not None:
                try:
                    comparison=score(MT.analyze(nl,{},secondary),goals,require_follower=True)
                    check["model_crosscheck"]=dict(scope="same_deck_first_order_only",
                        model_card={"name":secondary.name,"source":secondary.source,"title":secondary.title},
                        status="MODEL_TARGETS_MET" if rank(comparison)[:2]==(False,0) else "CANDIDATE_UNMET",
                        check=comparison)
                except (KeyError,ValueError,ArithmeticError,OSError) as exc:
                    secondary_error=str(exc)[:300]
            if "model_crosscheck" not in check:
                check["model_crosscheck"]=dict(status="NOT_RUN",model_card={"name":other},reason=secondary_error)
        check["devices"]=[{k:d[k] for k in ("name","region","id","sat_margin_mv")} for d in result.devices]
    elif family in DIGITAL:
        partition(spec,family)
        check.update(switch_check(spec,family))
        check.update(scope="ideal_switch_only",status="LOGIC_ONLY",performance="NOT_RUN")
    else:
        check["status"]="CONNECTIVITY_ONLY"
    return dict(family=family,netlist=nl.text,spec=spec,baseline=baseline,check=check,
                history=history,parameters=nl.params,fixture=[e.text for e in nl.elems if
                e.name not in {d["name"] for d in spec["devices"]}])


def spice_core(spec,family):
    # Reserve 0 for external ground. Inside a reusable subckt use a real pin.
    ports=spec["ports"]
    names=sum((ports[k] for k in ("inputs","outputs","power","ground")),[])
    nameset={n for d in spec["devices"] for n in d["pins"].values()}
    g="vss"
    while g in nameset:g+="_"
    def node(n):return g if n=="0" else n
    lines=["* Connectivity / size export. Map models and CDF before PDK use.",
           ".subckt cs_"+family+" "+" ".join(map(node,names))]
    for d in spec["devices"]:
        p=d["pins"]
        v=d["reference_params"]
        k=d["kind"]
        if k in ("nmos","pmos"):
            tail=f"{k} W={v['w']:.17g} L={v['l']:.17g}"
            roles="dgsb"
        else:
            tail=format(v["value" if k in ("r","c","l") else "dc"],".17g")
            roles="ab"
        lines.append(d["name"]+" "+" ".join(node(p[r]) for r in roles)+" "+tail)
    lines.append(".ends cs_"+family)
    return "\n".join(lines)+"\n"


def rf_testbench(req):
    # 0 dBm of available power into 50 ohms. The source is Thevenin,
    # so open-circuit sine amplitude is twice the matched peak.
    amp=2*math.sqrt(2*50*.001)
    v,f,cl=req["supply_v"],req["frequency_hz"],req["load_f"]
    rl=f"RL out 0 {req['load_ohm']:.15g}\n" if req["load_ohm"] else ""
    return (f"* RF transient template. Supply PDK nmos/pmos models before using.\n"
            f".include core.sp\nVRF src 0 SIN(0 {amp:.15g} {f:.15g})\nRPORT src raw 50\n"
            f"CISO raw clk 1u\nVBIAS bias 0 {v:.15g}\nRUP bias clk 100\nRDN clk 0 100\n"
            f"VCORE supply 0 {v:.15g}\nVPROBE supply vdd 0\nXDUT clk out vdd 0 cs_div2\n"
            f"CL out 0 {cl:.15g}\n{rl}.tran {1/(100*f):.12g} {40/f:.12g}\n.end\n")


def _page(req,d,svg,sheets):
    c=d["check"]
    status={"MODEL_TARGETS_MET":"一级模型已满足表列指标","CANDIDATE_UNMET":"候选方案 · 目标未全部达到",
            "CONNECTIVITY_ONLY":"仅核对连接","LOGIC_ONLY":"理想开关逻辑通过 · 时序待测"}[c["status"]]
    def fmt(v):return "—" if v is None else f"{v:.5g}"
    def row(items):return "<tr>"+"".join("<td>"+escape(str(x))+"</td>" for x in items)+"</tr>"
    rows=[]
    for k,g in req["goals"].items():
        current=c.get("metrics",{}).get(k,{})
        old=(d["baseline"] or {}).get("metrics",{}).get(k,{})
        goal=MT.goal_text(k,g)
        rows.append(row([k,goal,fmt(old.get("value")),fmt(current.get("value")),
                         "待测" if current.get("value") is None else "达到" if current["met"] else "未达到"]))
    data=[]
    note="仅核验表列指标。若还有其他约束，请交由助手用结构化目标补充。"
    if c.get("model_card"):
        note+=" 模型："+c["model_card"]["name"]+"（"+c["model_card"]["source"]+"；不是本次 PDK/Spectre 仿真）。"
    if c.get("sizing_profile")=="extended":
        note+=" 扩展尺寸仅用于新候选；W 为等效总电宽，真实指宽、指数量、长度设计规则和原作业尺寸参考需在 PDK 核对。"
    if c.get("model_crosscheck"):
        cross=c["model_crosscheck"]
        note+=" 同一尺寸跨模型复核："+cross["model_card"]["name"]+" "+cross["status"]+"。"
        unmet=[k for k,v in cross.get("check",{}).get("metrics",{}).items() if not v["met"]]
        if unmet:note+=" 未达标："+", ".join(unmet)+"。"
    if c.get("weak_inversion_sensitive_devices"):
        note+=" 小于 0.1 V 的低过驱动器件（模型敏感）："+", ".join(c["weak_inversion_sensitive_devices"])+"。"
    if d["family"] in DIGITAL:
        note="新建参考设计，器件尺寸为模板初值。仅通过理想开关逻辑检查，未验证瞬态、功耗和工艺。"
    if d["family"]=="custom":
        note="自定义候选仅完成连接检查，未验证功能和性能。"
    if d["verification"]["template"]=="generic":
        note+=" 当前为通用排布，请复核图面。"
    if d["verification"]["xschem_netlist"]=="NOT_RUN":
        note+=" 当前环境尚未执行 Xschem 回读。"
    if d["verification"].get("native_presentation"):
        note+=" 原生简洁展示副本："+d["verification"]["native_presentation"]+"；只显示动态实例名，精确尺寸见器件属性和参数表。原 .sch 保留。"

    if d.get("hierarchy"):
        hs=d["hierarchy"]["status"]
        if hs=="EXACT_NATIVE_XSCHEM_HIERARCHY":note+=" 已自动派生并逐器件、网络、参数核验可编辑 Xschem 层次工程；见 derived_hierarchy，真实 Virtuoso 仍未验收。"
        elif hs=="EXACT_FLAT_GRAPH_NATIVE_NOT_RUN":note+=" 层次网表与原候选逐端子一致，独立原生层次回读尚未运行；见 derived_hierarchy。"
        else:note+=" 层次生成或回读未通过，保留已确认平坦电路："+hs
    for dev in d["spec"]["devices"]:
        p=dev["reference_params"]
        val=("W "+eng(p["w"],"m")+"   L "+eng(p["l"],"m")) if "w" in p else eng(
             p.get("value",p.get("dc")),dict(r="Ω",c="F",l="H",i="A",v="V")[dev["kind"]])
        data.append(row([dev["name"],dev["kind"],val,"   ".join(k+" → "+v for k,v in dev["pins"].items())]))
    tests=("<h2>设计指标</h2><div class=scroll><table><tr><th>指标</th><th>目标</th><th>初始</th><th>最终</th><th>状态</th></tr>"+
           "".join(rows)+"</table></div>") if rows else ""
    if d["family"]=="div2":
        tests+=f"<p>负沿逻辑检查覆盖两种初态和 16 个下降沿。RF 测试模板设为 {req['frequency_hz']/1e9:.5g} GHz、50 Ω、0 dBm。频率、功耗和边沿时间需用真实瞬态波形核验。</p>"
    if c.get("outside_saturation") or c.get("reason"):
        tests+="<p>工作点需复核　"+escape(str(c.get("reason") or c["outside_saturation"]))+"</p>"
    views=""
    if sheets:
        names={"clock":"时钟缓冲","master":"主锁存器","slave":"从锁存器"}
        views='<div id="views"><button data-sheet="all">全图</button>'+''.join(
            '<button data-sheet="'+n+'">'+names[n]+'</button><template id="view_'+n+'">'+v+'</template>'
            for n,v in sheets.items())+'</div>'
    rail=f"{req['supply_v']:g} V" if d["family"]!="custom" else "自定义接口"
    return """<!doctype html><html lang=zh-CN><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<style>body{margin:auto;max-width:1260px;padding:22px;background:#f4f7fa;color:#152f45;font:15px/1.6 system-ui,sans-serif}small{color:#07716e;font-weight:650;letter-spacing:1px}
h1{margin:2px 0 6px;font-size:26px}h2{font-size:17px;margin-top:24px}p{color:#475c6e}header,nav{display:flex;gap:10px;align-items:center;flex-wrap:wrap;justify-content:space-between}button,b{padding:6px 12px;border-radius:6px;color:#184664;border:1px solid #c0d5e2;background:white;font:inherit}button{cursor:pointer}b{background:#e7f2fc}button:hover{background:#cdeef4}
#sheet,.scroll,pre{overflow:auto;border:1px solid #d7e2eb;border-radius:9px;background:white}#sheet{background:#f7fbfe;margin-top:10px}svg{display:block;width:100%;height:auto}table{width:100%;border-collapse:collapse;white-space:nowrap;text-align:left}td,th{padding:8px 13px;border-bottom:1px solid #e5ebef}th{color:#587083;font-size:13px}tr:last-child td{border:none}g[data-kind],td:first-child{cursor:pointer}g[data-kind]:hover .sym,g.focus .sym{stroke:#da5608;stroke-width:3}.wire.focus{stroke:#da5608;stroke-width:3}tr.focus{background:#fff1d8}pre{padding:14px}summary{cursor:pointer;margin-top:16px}#info{font:14px monospace;overflow-wrap:anywhere;color:#0b7475}</style>
<small>CMOS STUDIO　/　DESIGN</small><header><h1>"""+escape(TITLES[d["family"]])+"</h1><b>"+status+"</b></header><p>"+escape(req["request"])+"""</p>
<nav><span>"""+rail+"　·　"+str(len(data))+" 个器件　·　端子与网表一致</span>"+"""
<div><button id=minus>−</button> <button id=fit>适应</button> <button id=plus>＋</button></div></nav>
"""+views+"""<div id=sheet>"""+svg+"""</div><p id=info>点选器件或下表中的实例，查看参数和相连网络。</p>"""+tests+"<p>"+escape(note)+"</p>"+"""
<h2>器件与网络</h2><div class=scroll><table id=parts><thead><tr><th>实例</th><th>类型</th><th>参数</th><th>端子与网名</th></tr></thead><tbody>"""+"".join(data)+"""</tbody></table></div>
<details><summary>设计网表与独立测试源</summary><pre>"""+escape(d["netlist"])+"""</pre></details>
<p>图中为设计核心，参考地 0 引出为独立地端。测试源和外接负载见网表。只评价上表列出的指标。结果未经过实际 PDK、Spectre、DRC、LVS 或 PEX 验证。</p>
<script>
const q=id=>document.getElementById(id),full=q("sheet").firstElementChild;let drawing=full;
let scale=1;
function zoom(s){scale=Math.min(6,Math.max(.5,s));drawing.style.width=100*scale+"%"}
q('minus').onclick=()=>zoom(scale/1.3);q('fit').onclick=()=>zoom(1);q('plus').onclick=()=>zoom(scale*1.3);
const parts=[...document.querySelectorAll('#parts tbody tr')];let symbols=[...drawing.querySelectorAll('g[data-kind]')];
function select(n){
 const nets=new Set([...drawing.querySelectorAll('g[data-pin]')].filter(e=>e.dataset.device===n).map(e=>e.dataset.net));
 for(const g of symbols)g.classList.toggle('focus',g.dataset.device===n);
 for(const w of drawing.querySelectorAll('.wire'))w.classList.toggle('focus',nets.has(w.dataset.net));
 for(const t of parts){let focus=t.cells[0].textContent===n;t.classList.toggle('focus',focus);if(focus)q('info').textContent=[...t.cells].map(c=>c.textContent).join('　')}
}
for(const t of parts)t.onclick=()=>select(t.cells[0].textContent);
function bind(){symbols=[...drawing.querySelectorAll('g[data-kind]')];for(const g of symbols)g.onclick=()=>select(g.dataset.device)}
bind();
for(const button of document.querySelectorAll('[data-sheet]'))button.onclick=()=>{
 const id=button.dataset.sheet;
 drawing=id==='all'?full:q('view_'+id).content.firstElementChild.cloneNode(true);
 q('sheet').replaceChildren(drawing);zoom(1);bind();select('');
 for(const t of parts)t.hidden=!symbols.some(g=>g.dataset.device===t.cells[0].textContent);
 q('info').textContent=button.textContent+' · '+symbols.length+' 个器件';
};
</script></html>"""


def design(request, *, family="auto", supply_v=None, load_ohm=None, load_f=None,
           goals=None, frequency_hz=None, search="de", n_scan=24, candidate=None, output=None, values=None, model_card="smic018_typ",miller_sizing="standard"):
    if search not in ("de","lhs","off") or type(n_scan) is not int or not 10<=n_scan<=512:
        raise ValueError("Expected search=de/lhs/off and n_scan=10..512")
    req=requirements(request,family,supply_v,load_ohm,load_f,goals,frequency_hz,model_card,miller_sizing)
    if candidate is not None and req["family"]!="custom":
        raise ValueError("指定候选网表需要选择 custom，避免被模板覆盖")
    if values is not None:
        if not goals and goals is not None:raise ValueError("参数回填至少需要一个设计目标")
        if req["family"] not in ANALOG:
            raise ValueError("参数回填需要指定原模拟拓扑")
        if goals is not None:req["goals"]=OP._parse_goals(goals)
    options=("cs","cg","cascode") if req["family"]=="amplifier" else (req["family"],)
    alternatives=[]
    for f in options:
        try:
            alternatives.append(_candidate(req,f,search,n_scan,candidate,values))
        except ValueError:
            if len(options)==1:raise
    if not alternatives:raise ValueError("No validated candidate")
    if len(alternatives)>1:alternatives.sort(key=lambda a:rank(a["check"]))
    d=alternatives[0]
    d["alternatives"]=[dict(family=a["family"],check=a["check"]) for a in alternatives[1:]]
    # Convert the solver's reference node to an explicit subcircuit pin. Recheck
    # each identity and scalar against the analyzed instance, before freezing.
    spec=d["spec"]
    core=spice_core(spec,d["family"])
    nets={n for dev in spec["devices"] for n in dev["pins"].values()}
    ground="vss"
    while ground in nets:ground+="_"
    def mapped(n):return ground if n=="0" else n
    ports={k:[mapped(n) for n in ns] for k,ns in spec["ports"].items()}
    source=dict(netlist=core,model_types={"nmos":"nmos","pmos":"pmos"},ports=ports)
    frozen=confirmed_draw.prepare(**source)
    import copy
    drawing=copy.deepcopy(frozen["stage_spec"])
    for dev,actual in zip(spec["devices"],drawing["devices"],strict=True):
        expected={k:mapped(n) for k,n in dev["pins"].items()}
        if actual["pins"]!=expected or actual["kind"]!=dev["kind"] or actual["name"]!=dev["name"]:
            raise ValueError("Core export changed device terminals")
        values=dev["reference_params"]
        if "model" in actual:
            if any(float(actual["parameters"][k])!=values[k] for k in ("w","l")) or values["nf"]!=1 or values["m"]!=1:
                raise ValueError("Core export changed MOS sizing")
        elif float(actual["value"])!=values.get("value",values.get("dc")):
            raise ValueError("Core export changed element value")
        actual["reference_params"]=values
    d["spec"]=drawing
    root=Path(output or api.out_dir())/"designs"
    root.mkdir(parents=True,exist_ok=True)
    path=Path(tempfile.mkdtemp(prefix=d["family"]+"_",dir=root)).resolve()
    exported=confirmed_draw.build(**source,expected_source_sha256=frozen["source_sha256"],
                                  destination=path/"confirmed")
    if exported["verification"]["xschem_netlist"]=="FAILED":
        raise ValueError("Xschem 回读失败，已停止交付。检查 "+exported["files"]["receipt"])
    result=json.loads(Path(exported["files"]["plan"]).read_text(encoding="utf-8"))
    svg=Path(exported["files"]["svg"]).read_text(encoding="utf-8")
    d["verification"]=dict(**exported["verification"],source_terminals=len(result["source_terminals"]),
                           source_sha256=exported["source_sha256"],template=result["presentation_template"])
    hierarchy_files={}
    if d["family"]!="custom":
        from .xschem_backend import miller_presentation, compact_presentation, native_presentation_svg
        try:
            presentation_builder=miller_presentation if (d["family"]=="miller" and d["verification"]["template"]=="conventional_miller_differential") else compact_presentation
            presentation=presentation_builder(frozen["stage_spec"],exported["files"]["xschem"],path/"presentation")
            d["verification"]["native_presentation"]=presentation["verification"]["xschem_netlist"]
            if presentation["verification"]["xschem_netlist"]!="FAILED":
                hierarchy_files["presentation.sch"]=str(path/"presentation"/"schematic.sch")
            hierarchy_files["presentation.json"]=str(path/"presentation"/"presentation.json")
            for name in ("schematic.spice","xschem_netlist.log"):
                if (path/"presentation"/name).is_file():
                    hierarchy_files["presentation_"+name]=str(path/"presentation"/name)
            if presentation["verification"]["xschem_netlist"]=="EXACT":
                try:
                    visual=native_presentation_svg(path/"presentation",presentation["dynamic_instance_labels"])
                except (ValueError,ArithmeticError,OSError,RuntimeError,SyntaxError,subprocess.SubprocessError) as exc:
                    visual={"status":"REVIEW","reason":str(exc)[:300]}
                (path/"presentation"/"visual.json").write_text(json.dumps(visual,ensure_ascii=False,indent=2),encoding="utf-8")
                d["verification"]["native_presentation_visual"]=visual["status"]
                hierarchy_files["presentation_visual.json"]=str(path/"presentation"/"visual.json")
                if (path/"presentation"/"presentation.svg").is_file():
                    hierarchy_files["presentation.svg"]=str(path/"presentation"/"presentation.svg")
            else:d["verification"]["native_presentation_visual"]="NOT_RUN"
        except (ValueError,ArithmeticError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
            d["verification"]["native_presentation"]="FAILED"
            d["verification"]["native_presentation_reason"]=str(exc)[:300]
    if d["family"] in ("dff","div2"):
        from .derive_hierarchy import export_design_hierarchy
        try:
            derived=export_design_hierarchy(frozen,d["family"],path/"derived_hierarchy")
            hierarchy_files.update(derived.pop("files",{}))
            d["hierarchy"]=derived
        except (ValueError,ArithmeticError,OSError,RuntimeError) as exc:
            # Preserve the independently confirmed flat design. Do not
            # publish partial native hierarchy artifacts as an accepted sidecar.
            d["hierarchy"]={"status":"DERIVATION_FAILED","reason":str(exc)[:400],"native_virtuoso":"NOT_RUN"}
    if d["family"]=="miller":
        from .opamp_bench import build as build_opamp_bench
        bench,bench_paths=build_opamp_bench(core,frozen["stage_spec"],req,d["parameters"],path/"opamp_benches")
        d["opamp_benches"]=bench
        hierarchy_files.update(bench_paths)
    sheets={}
    files={"design.sp":d["netlist"],"core.sp":core}
    if d["family"] in ("div2","dff"):
        from .stage_views import cuts
        partition(drawing,d["family"])
        for name,cut in cuts(drawing).items():
            _,sheet=stage_render.plan(cut)
            files[name+".svg"]=sheets[name]=sheet
    files["index.html"]=_page(req,d,svg,sheets)
    files["design.json"]=json.dumps(sanitize(dict(requirements=req,**d)),ensure_ascii=False,allow_nan=False,indent=2)
    if d["family"]=="div2":files["rf_bench.sp"]=rf_testbench(req)
    for filename,value in files.items():
        (path/filename).write_bytes(value.encode("utf-8"))
    return sanitize(dict(requirements=req,family=d["family"],check=d["check"],verification=d["verification"],
                  parameters=d["parameters"],hierarchy=d.get("hierarchy"),opamp_benches=d.get("opamp_benches"),files={**{n:str(path/n) for n in files},**{Path(v).name:v for v in exported["files"].values()},**hierarchy_files}))


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("request")
    parser.add_argument("--search",choices=("de","lhs","off"),default="de")
    parser.add_argument("--output")
    args=parser.parse_args()
    print(json.dumps(design(args.request,search=args.search,output=args.output),ensure_ascii=False,indent=2))
