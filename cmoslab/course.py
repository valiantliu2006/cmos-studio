"""Reproducible teaching examples; no OA or external simulator operations."""
from __future__ import annotations

import base64
import json
import tempfile
from html import escape
from pathlib import Path

from . import api, __version__
from .design import design
from .synthesis import TITLES, ANALOG

GROUPS = {
    "exp1": ("cs", "cg", "sf", "cascode"),
    "exp2": ("miller",),
    "exp3": ("inv", "tg", "div2"),
}
EVIDENCE = {
    "exp1": ["原生原理图和工作点", "输入输出瞬态", "交流增益", "共源输入输出阻抗", "参数与四电路比较"],
    "exp2": ["理想闭环测试", "两级运放直流与瞬态", "差模增益和带宽", "相位裕度与共模范围",
             "实际闭环测试", "理想与实际、开环与闭环比较"],
    "exp3": ["反相器和传输门瞬态", "独立测试台与匹配网络", "前仿波形、频率、边沿及功耗",
             "实际版图", "DRC", "LVS", "PEX", "提取后波形、频率、边沿及功耗"],
}
LABELS = {"MODEL_TARGETS_MET":"一级模型满足筛选目标", "CANDIDATE_UNMET":"存在未达标项",
          "LOGIC_ONLY":"理想逻辑通过，待测时序", "ERROR":"生成失败", "PENDING":"等待生成"}


def example(group, family):
    if group=="exp1":
        return dict(request=TITLES[family]+"，1.8 V，负载 5 kΩ"+
                    ("，交流增益大于 16 dB" if family!="sf" else "，仅以 −3 dB 作为调参参考"),
                    supply_v=1.8,load_ohm=5000,
                    goals={"ac_gain_db":-3} if family=="sf" else None)
    if group=="exp2":
        return dict(request="实验二，两级 Miller 运放，供电 1.8 V，负载 1 pF",supply_v=1.8,
                    load_f=1e-12,goals={"gain_db": {"op":"min","value":54.00000000000001}})
    if family=="div2":
        return dict(request="下降沿二分频器，供电 1.8 V，输入 2.8 GHz、50 Ω、0 dBm，负载 10 fF",
                    supply_v=1.8, frequency_hz=2.8e9,load_f=1e-14)
    return dict(request="供电 1.8 V，"+TITLES[family], supply_v=1.8)


def _save(root, state):
    tmp = root / "manifest.tmp"
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2, allow_nan=False),encoding="utf-8")
    tmp.replace(root / "manifest.json")


def _review(root, state):
    panels=[]
    for job in state["cases"]:
        label = TITLES[job["family"]]
        title = job["group"].upper()+"　"+label
        status = LABELS[job["status"]]
        if job["status"]=="ERROR":
            panels.append("<h2>"+title+"</h2><p>生成失败　"+escape(job["error"])+"</p>")
            continue
        svg = (root/job["files"]["schematic.svg"]).read_bytes()
        val = base64.b64encode(svg).decode("ascii")
        metrics=[]
        for key, entry in job["check"].get("metrics",{}).items():
            number = "待测" if entry["value"] is None else format(entry["value"],".6g")
            metrics.append(f'<li>{escape(key)}　{number}　{"达标" if entry["met"] else "待改进或待测"}</li>')
        hierarchy=job.get("hierarchy")
        model=job["check"].get("model_card")
        card_note="<p>一级模型："+escape(model["name"])+" · "+escape(model["source"])+"（非本次 PDK 仿真）</p>" if model else ""
        if job["check"].get("sizing_profile")=="extended":
            card_note+="<p>扩展等效总电宽候选；真实指宽、指数量、长度及低过驱动模型误差均须 PDK 复核。</p>"
        cross=job["check"].get("model_crosscheck")
        if cross:
            misses=[k for k,v in cross.get("check",{}).get("metrics",{}).items() if not v["met"]]
            card_note+=("<p>同一网表跨卡复核："+escape(cross["model_card"]["name"])+" · "+escape(cross["status"])+
                " · "+escape(", ".join(misses))+"</p>")

        if job.get("opamp_benches"):
            card_note+="<p>独立差模、共模、闭环与理想参考测试台已生成；真实模型和开环偏置待现场确认，未仿真。</p>"
        if job.get("course_benches"):
            card_note+="<p>独立 DC/AC/瞬态或逻辑/RF/静态测试台；真实模型与测量尚待现场提供。</p>"
        for name, fixture in job.get("fixture_views",{}).items():
            card_note+="<p>"+escape(name)+"："+escape(fixture.get("native_xschem_hierarchy",fixture.get("status","NOT_RUN")))+"；外部激励为显式端口，未仿真。</p>"
        visual=job["verification"].get("native_presentation_visual")
        if visual:card_note+="<p>原生展示预审："+escape(visual)+"</p>"
        hierarchy_note="<p>层次工程审查："+escape(hierarchy["status"])+"；真实 Virtuoso 待验收。</p>" if hierarchy else ""
        panels.append(f'<details open><summary>{title}　{status}</summary><p>{escape(job["request"])}</p>'
                      f'<img alt="{label}" src="data:image/svg+xml;base64,{val}"><ul>{"".join(metrics)}</ul>'
                      f'{card_note}{hierarchy_note}<p>工作目录内详情　{escape(job["files"]["index.html"])}</p></details>')
    page = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>课程电路预审</title>
<style>body{font:15px/1.6 system-ui,sans-serif;color:#17334b;background:#f4f7fa;margin:24px auto;max-width:1060px;padding:0 16px}
details{background:white;padding:18px;margin:16px 0;border:1px solid #d2dee5;border-radius:10px}summary{cursor:pointer;font-weight:650;font-size:18px;color:#006968}
img{width:100%;max-height:620px;object-fit:contain}p{overflow-wrap:anywhere}</style>
<h1>课程电路预审</h1><p>新建候选。模拟为一级模型，数字为开关逻辑。跟随器的 −3 dB 只用于搜索。
真实工艺、原生导入、时序和物理验证仍需独立证据。详情路径相对于本次运行目录。</p>"""
    (root/"review.html").write_text(page+"".join(panels)+"</html>", encoding="utf-8")


def course(experiment="all", search="de", n_scan=24, model_card="smic018_typ", miller_sizing="extended"):
    if experiment not in ("all", *GROUPS):
        raise ValueError("experiment must be all, exp1, exp2 or exp3")
    if search not in ("de", "lhs", "off") or type(n_scan) is not int or not 10<=n_scan<=512:
        raise ValueError("Expected search=de/lhs/off and n_scan=10..512")
    if model_card not in ("smic018_typ","smic018_tt"):
        raise ValueError("model_card must be smic018_typ or smic018_tt")
    if miller_sizing not in ("standard","extended"):
        raise ValueError("miller_sizing must be standard or extended")
    groups = list(GROUPS) if experiment=="all" else [experiment]
    parent = Path(api.out_dir())/"course"
    parent.mkdir(parents=True,exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix=experiment+"_",dir=parent)).resolve()
    jobs = [dict(group=g,family=f,status="PENDING") for g in groups for f in GROUPS[g]]
    state = dict(version=__version__,scope="NEW_CANDIDATES_ONLY",experiment=experiment,
                 search=search,n_scan=n_scan,model_card=model_card,miller_sizing=miller_sizing,cases=jobs,course_complete=False,
                 evidence={g:{k:"NOT_RUN" for k in EVIDENCE[g]} for g in groups})
    _save(root,state)
    for job in jobs:
        g,f = job["group"],job["family"]
        args = example(g,f)
        job["request"]=args["request"]
        try:
            result=design(**args,family=f,output=root/g,search=search,n_scan=n_scan,
                          model_card=model_card if f in ANALOG else "smic018_typ",
                          miller_sizing=miller_sizing if f=="miller" else "standard")
            job.update(status=result["check"]["status"],check=result["check"],
                       verification=result["verification"],requirements=result["requirements"],
                       parameters=result["parameters"],hierarchy=result.get("hierarchy"),opamp_benches=result.get("opamp_benches"),course_benches=result.get("course_benches"),
                       files={k:Path(path).relative_to(root).as_posix() for k,path in result["files"].items()})
            if f=="div2" and result.get("course_benches"):
                from .course_bench import divider_fixture_view
                core_path=Path(result["files"]["core.sp"])
                try:
                    view,paths=divider_fixture_view(core_path.read_bytes().decode("utf-8"),result["course_benches"],core_path.parent/"rf_fixture")
                    job["fixture_views"]={"rf_network":view}
                    job["files"].update({f"rf_fixture/{k}":Path(v).relative_to(root).as_posix() for k,v in paths.items()})
                except (ValueError,ArithmeticError,OSError,RuntimeError) as exc:
                    job["fixture_views"]={"rf_network":{"status":"FAILED","reason":str(exc)[:400],"native_virtuoso":"NOT_RUN"}}
            if f=="miller" and result.get("opamp_benches"):
                from .opamp_bench import fixture_view
                core_path=Path(result["files"]["core.sp"])
                core=core_path.read_bytes().decode("utf-8")
                job["fixture_views"]={}
                for name,closed in (("open",False),("closed",True)):
                    dest=core_path.parent/("opamp_fixture_"+name)
                    try:
                        view,paths=fixture_view(core,result["opamp_benches"],dest,closed=closed)
                        job["fixture_views"][name]=view
                        job["files"].update({f"opamp_fixture_{name}/{k}":Path(v).relative_to(root).as_posix() for k,v in paths.items()})
                    except (ValueError,ArithmeticError,OSError,RuntimeError) as exc:
                        job["fixture_views"][name]={"status":"FAILED","reason":str(exc)[:400],"native_virtuoso":"NOT_RUN"}
        except (ValueError, ArithmeticError, OSError, RuntimeError) as exc:
            job.update(status="ERROR",error=str(exc)[:400])
        _save(root,state)
    _review(root,state)
    return dict(version=__version__,directory=str(root),manifest=str(root/"manifest.json"),
                review=str(root/"review.html"),course_complete=False,
                cases=[{k:v for k,v in j.items() if k in ("family","status","error")} for j in jobs],
                next_step="读取 manifest.json，按 cmos_help('course') 继续原生实验、核验与报告。")
