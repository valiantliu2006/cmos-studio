"""对外的高层接口：把“读网表 → 分析 → 扫描 / 灵敏度 → 优化 → Spectre 复核 → 面板”封装成几个函数。

每个函数返回 ``{"text", "data", "files"}``：``text`` 是给人工智能读的 markdown，``data`` 是可转 JSON 的结构化结果
（只放关键数字，曲线太长不放在这里），``files`` 是落盘的文件（完整结果保存在工作区 ``out/cmoslab/`` 下，面板从那里取曲线）。
MCP 工具（server/serve_mcp.py）、命令行、面板生成器都走这里。

耗时长的操作（优化、Spectre、PDK 提取）可以放进后台任务：:func:`start_job` 立刻返回任务号，:func:`job` 查结果。
"""
from __future__ import annotations

import json
import math
import os
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path

from . import metrics as MT
from . import process as P

ERROR_HINT = "把报错原文和网表（或 cmos_describe 的结果）给用户看，说明是哪一行、哪个参数；不要猜着改。"


# ---------------------------------------------------------------- 路径
def plugin_root() -> str:
    return str(Path(__file__).resolve().parent.parent)


def project_dir() -> str:
    return os.environ.get("ZCODE_PROJECT_DIR") or os.getcwd()


def out_dir() -> str:
    d = os.environ.get("CMOSLAB_OUT") or os.path.join(project_dir(), "out", "cmoslab")
    os.makedirs(d, exist_ok=True)
    os.makedirs(os.path.join(d, "jobs"), exist_ok=True)
    return d


def resolve_path(path: str) -> str:
    """网表路径：绝对路径 → 相对工作区 → 插件自带的 examples/。"""
    if not path:
        raise ValueError("要给网表：path（文件路径）或 text（网表正文）")
    if os.path.isabs(path):
        return path
    for base in (project_dir(), os.path.join(plugin_root(), "examples")):
        p = os.path.join(base, path)
        if os.path.isfile(p):
            return p
    raise FileNotFoundError(f"找不到网表 {path!r}（找了工作区 {project_dir()!r} 和插件的 examples/）")


def _load(path=None, text=None, process=None):
    from . import netlist as N
    proc = P.load(process) if process else None
    if text:
        nl = N.parse(text, name=path or "netlist", process=proc)
        src = path or "(inline)"
    else:
        src = resolve_path(path)
        nl = N.load(src, proc)
    proc = nl.resolve_process(None)
    return nl, proc, src


def _jd(o):
    """json.dump 的兜底：复数写成 [实部, 虚部]，numpy 标量转成 Python 数。"""
    if isinstance(o, complex):
        return [o.real, o.imag]
    if hasattr(o, "item"):
        return o.item()
    if hasattr(o, "tolist"):
        return o.tolist()
    return str(o)


def _meta(kind: str, nl, src: str, proc, values=None) -> dict:
    """每个落盘结果都带一份来源信息：面板靠它找同一电路的其它结果。"""
    return {"kind": kind, "title": nl.title, "path": src, "process": proc.name, "process_title": proc.title,
            "time": time.strftime("%Y-%m-%d %H:%M:%S"), "variables": vars_table(nl)}


def _save(name: str, obj) -> str:
    p = os.path.join(out_dir(), name)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(MT._jsonable(obj), f, ensure_ascii=False, default=_jd)
    return p


def _round(o, nd: int = 6):
    if isinstance(o, dict):
        return {k: _round(v, nd) for k, v in o.items() if v is not None}
    if isinstance(o, (list, tuple)):
        return [_round(v, nd) for v in o]
    if isinstance(o, float):
        return round(o, nd) if math.isfinite(o) else None
    if isinstance(o, complex):
        return [_round(o.real, nd), _round(o.imag, nd)]
    return o


def _num(x):
    """数字可以带单位后缀（"0.3p"、"1meg"）。"""
    from .units import parse_value
    return parse_value(x) if isinstance(x, str) else x


def _vals(nl, values) -> dict:
    """参数值：键不分大小写，值可以是带单位的字符串（"10u"、"1meg"）。空返回 {}。"""
    from .units import parse_value
    if not values:
        return {}
    return {nl.canon(k): (parse_value(v) if isinstance(v, str) else float(v)) for k, v in values.items()}


def _ok(text: str, data=None, files=None) -> dict:
    return {"ok": True, "text": text, "data": data or {}, "files": files or {}}


def fail(msg: str, hint: str = ERROR_HINT) -> dict:
    return {"ok": False, "text": f"出错：{msg}\n\n{hint}", "data": {"error": msg}, "files": {}}


# ---------------------------------------------------------------- 环境
def status() -> dict:
    """环境自检：插件、Python、工艺卡、示例、虚拟机通道。不输出密码。"""
    from . import vmware as VM
    ex_dir = os.path.join(plugin_root(), "examples")
    examples = []
    if os.path.isdir(ex_dir):
        for fn in sorted(os.listdir(ex_dir)):
            if fn.endswith((".sp", ".spc", ".cir", ".scs", ".net")):
                try:
                    nl, proc, src = _load(fn)
                    examples.append({"name": fn, "path": src, "title": nl.title, "process": proc.name,
                                     "variables": len(nl.variables), "goals": len(nl.goals)})
                except Exception as ex:                          # noqa: BLE001
                    examples.append({"name": fn, "path": os.path.join(ex_dir, fn), "error": str(ex)[:120]})
    try:
        vm = VM.status_text()
    except Exception as ex:                                      # noqa: BLE001
        vm = f"（检查失败：{type(ex).__name__}: {ex}）"
    procs = []
    for name in P.available():
        try:
            pr = P.load(name)
            procs.append({"name": name, "title": pr.title, "vdd": pr.vdd, "tech": pr.tech, "source": pr.source})
        except Exception:                                       # noqa: BLE001
            procs.append({"name": name, "title": "（加载失败）"})
    from . import __version__
    data = {"version": __version__, "plugin_root": plugin_root(), "project_dir": project_dir(), "out_dir": out_dir(), "python": sys.executable,
            "processes": procs, "examples": examples, "vm": vm}
    L = ["cmos-studio 环境自检：", f"- 插件版本：{__version__}", f"- Python：{sys.executable}", f"- 工作区：{project_dir()}", f"- 结果目录：{out_dir()}",
         "- 工艺卡：" + "，".join(f"{p['name']}（{p.get('title', '')}）" for p in procs),
         "- 示例网表：" + ("，".join(f"{e['name']}（{e.get('process', '')}，{e.get('variables', '?')} 个可调变量）" for e in examples) or "无"),
         f"- 虚拟机通道：{vm}"]
    return _ok("\n".join(L), data)


# ---------------------------------------------------------------- 网表
def describe(path=None, text=None, process=None) -> dict:
    """读懂网表：标题、工艺、可调变量（含范围、对数/线性、是否锁定）、输入输出、目标、元件列表。"""
    from .units import eng
    try:
        nl, proc, src = _load(path, text, process)
    except Exception as ex:                                      # noqa: BLE001
        return fail(str(ex))
    vars_ = []
    for name, v in nl.variables.items():
        s = f"{v.name} = {eng(v.value, v.unit)}"
        if v.lo is not None or v.hi is not None:
            s += f"，范围 [{eng(v.lo, v.unit) if v.lo is not None else '-∞'}, {eng(v.hi, v.unit) if v.hi is not None else '+∞'}]"
        s += "，对数" if v.log else "，线性"
        if v.locked:
            s += "，**锁定**（用户固定，优化器不动）"
        if v.label and v.label != v.name:
            s += f"，{v.label}"
        vars_.append({"name": v.name, "value": v.value, "lo": v.lo, "hi": v.hi, "log": v.log, "locked": v.locked,
                      "unit": v.unit, "label": v.label or v.name})
    L = [f"【{nl.title}】（{src}）", f"- 工艺：{proc.name}（{proc.title}，VDD {proc.vdd:g} V）",
         f"- 输入：{', '.join(nl.inps) or '自动识别（带 AC 的电压源；没有就取驱动栅极的电压源）'}；"
         f"输出：{', '.join(nl.outs) or '无'}；反馈 β = {nl.beta:g}"]
    if vars_:
        L.append(f"- 可调变量 {len(vars_)} 个：")
        for v in vars_:
            s = f"  - {v['name']} = {eng(v['value'], v['unit'])}"
            if v["lo"] is not None or v["hi"] is not None:
                s += f"，范围 [{eng(v['lo'], v['unit']) if v['lo'] is not None else '-∞'}, {eng(v['hi'], v['unit']) if v['hi'] is not None else '+∞'}]"
            s += "，对数坐标" if v["log"] else "，线性坐标"
            if v["locked"]:
                s += "，**已锁定**（用户固定，优化器不动它）"
            L.append(s)
    if nl.cmfb:
        L.append(f"- 共模反馈 {len(nl.cmfb)} 组：" + "；".join(f"drive {c.get('drive')} → sense {c.get('sense')} = {c.get('target')}" for c in nl.cmfb))
    if nl.goals:
        L.append("- 设计目标（网表里写的）：" + "；".join(f"{k} {g.get('op', '')} {g.get('value', '')}" for k, g in nl.goals.items()))
    L.append("- 元件：")
    L += [f"  - {e.text}" for e in nl.elems if e.text]
    if nl.warnings:
        L.append("- ⚠ 解析警告：" + "；".join(nl.warnings))
    if nl.skipped:
        L.append(f"- 没有建模、已跳过的语句：{', '.join(nl.skipped)}")
    data = {"path": src, "title": nl.title, "process": proc.name, "process_title": proc.title, "vdd": proc.vdd,
            "inputs": list(nl.inps), "outputs": list(nl.outs), "beta": nl.beta, "variables": vars_,
            "params": dict(nl.params), "goals": {k: dict(v) for k, v in nl.goals.items()}, "cmfb": list(nl.cmfb),
            "elements": [e.text for e in nl.elems if e.text], "warnings": list(nl.warnings)}
    return _ok("\n".join(L), _round(data))


def _circuit(nl, values, proc) -> dict:
    """面板画电路图要的最小信息：代入参数后的器件与连接。"""
    circ = nl.resolve({k: float(v) for k, v in {**nl.params, **(values or {})}.items()}, proc)
    return {"moses": [{"name": m.name, "type": m.type, "d": m.d, "g": m.g, "s": m.s, "b": m.b, "w": m.w, "l": m.l,
                       "nf": m.nf, "m": m.m} for m in circ.moses],
            "elems": [{"kind": e.kind, "name": e.name, "a": e.nodes[0] if e.nodes else "0", "b": e.nodes[1] if len(e.nodes) > 1 else "0",
                       "value": e.value, "dc": e.dc, "ac": e.ac, "gain": e.gain, "n": len(e.nodes),
                       "nodes": list(e.nodes), "vname": e.vname} for e in circ.elems],
            "outs": [o.lower() for o in circ.outs], "ins": [circ.elem(s).name for s in circ.inps], "vdd": proc.vdd,
            "title": nl.title, "supply": list(circ.supply)}


# ---------------------------------------------------------------- 分析
def analyze(path=None, text=None, values=None, process=None, bias_windows=False, tag="analysis") -> dict:
    """完整分析一组参数：直流 → 在工作点上重新线性化 → 交流 / 零极点 / 环路 / 闭环 / 噪声 / 阶跃 / 摆幅 / 共模范围。
    ``values`` 里给的参数会覆盖网表默认值（用户设定或上一轮优化的结果）。"""
    try:
        nl, proc, src = _load(path, text, process)
        values = _vals(nl, values)
        t0 = time.time()
        r = MT.analyze(nl, values, proc, bias_windows=bias_windows)
        dt = time.time() - t0
    except Exception as ex:                                      # noqa: BLE001
        return fail(f"{type(ex).__name__}: {ex}")
    from . import topology as TOPO
    from .bias import windows_text
    L = [r.summary()]
    if r.setup.get("inputs_auto"):
        L.append(f"  （输入源是自动识别的：{', '.join(r.setup.get('inputs') or [])}；要指定就在网表里写 .in <电压源名>）")
    if r.ok:
        L += ["", "器件工作点（" + ("闭环" if r.setup.get("closed_op") else "当前") + "工作点上的小信号参数）：", r.table()]
        topo = r.topo or {}
        if topo.get("type"):
            L += ["", "拓扑识别：" + (TOPO.text(topo) if topo.get("type") != "unknown" else f"{topo.get('type_cn', '未知')}")]
        if r.bias_windows:
            L += ["", windows_text(r.bias_windows)]
    L += ["", f"（分析用时 {dt * 1e3:.0f} ms；网表 {src}；工艺 {proc.name}）"]
    full = r.to_dict(curves=True)
    full["circuit"] = _circuit(nl, values, proc)
    full["meta"] = _meta("analysis", nl, src, proc)
    files = {"json": _save(f"{tag}.json", full)}
    m = r.metrics
    keys = ("gain_db", "gbw_hz", "p1_hz", "p2_hz", "z1_hz", "z1_rhp", "pm_deg", "gm_db", "f_ug_hz", "t_dc_db", "cl_stable",
            "cl_gain_db", "cl_bw_hz", "cl_peaking_db", "cl_zeta", "cl_rise_ns", "cl_overshoot_pct", "cl_settle_ns", "rout_ohm",
            "rin_ohm", "cin_pf", "cmrr_db", "psrr_db", "en_1k_nv", "en_floor_nv", "flicker_hz", "noise_rms_uv", "noise_closed",
            "sr_v_us", "swing_v", "vout_lo_v", "vout_hi_v", "icmr_lo_v", "icmr_hi_v", "power_uw", "idd_ua", "margin_min_mv",
            "vov_min_mv", "vov_max_mv", "area_um2")
    data = _round({"metrics": {k: m[k] for k in keys if k in m}, "goals": r.goals, "residual": r.residual, "values": r.values,
                   "nodes": r.nodes, "devices": r.devices, "poles": r.poles, "zeros": r.zeros, "loop": r.loop, "closed": r.closed,
                   "swing": r.swing, "warnings": r.warnings, "setup": r.setup, "bias_windows": r.bias_windows, "elapsed_ms": dt * 1e3,
                   "topology": {k: v for k, v in (r.topo or {}).items() if k in ("type", "type_cn", "type_en", "stages", "hand", "slew_rate", "miller")}})
    return _ok("\n".join(L), data, files)


# ---------------------------------------------------------------- 扫描
def _values_1d(nl, name, values, lo, hi, n, log):
    from . import sweep as SW
    return SW._values(nl, nl.canon(name), values, lo, hi, n, log)


def sweep(path=None, text=None, variable=None, lo=None, hi=None, n=21, log=None, values=None, process=None, full=False,
          metrics=("gain_db", "gbw_hz", "pm_deg", "power_uw", "margin_min_mv"), tag="sweep") -> dict:
    """扫一个变量（其余参数固定在 ``values`` 或网表默认值），看各项指标怎么变，并给出每个指标的最优点。"""
    try:
        from . import sweep as SW
        nl, proc, src = _load(path, text, process)
        if not variable:
            return fail("要指定扫哪个变量（variable）", "可选的变量见 cmos_describe 的“可调变量”。")
        sw = SW.sweep(nl, variable, lo=_num(lo), hi=_num(hi), n=n, log=log, process=proc, base=_vals(nl, values), full=full)
    except Exception as ex:                                      # noqa: BLE001
        return fail(f"{type(ex).__name__}: {ex}")
    from .units import eng
    L = [f"【{nl.title}】扫描 {sw.variable}（{len(sw.values)} 点；网表 {src}）", sw.text(metrics=metrics)]
    ops = {"gain_db": "max", "gbw_hz": "max", "pm_deg": "max", "margin_min_mv": "max", "power_uw": "min", "cl_overshoot_pct": "min",
           "cl_peaking_db": "min", "en_1k_nv": "min", "noise_rms_uv": "min", "swing_v": "max"}
    best = {}
    for mk in metrics:
        op = ops.get(mk)
        if op is None:
            continue
        b = sw.best(mk, op)
        if b:
            best[mk] = {"value": b["value"], "metric": b["metrics"].get(mk), "values": b.get("values")}
            L.append(f"  {mk} {'最高' if op == 'max' else '最低'}：{sw.variable} = {eng(b['value'])} 时 {mk} = {eng(b['metrics'].get(mk, float('nan')))}")
    d = sw.to_dict()
    d["meta"] = _meta("sweep", nl, src, proc)
    d["circuit"] = _circuit(nl, _vals(nl, values), proc)
    files = {"json": _save(f"{tag}.json", d)}
    return _ok("\n".join(L), _round({"variable": d["variable"], "values": d["values"], "best": best,
                                     "points": [{"value": p["value"], "ok": p["ok"], "metrics": p["metrics"], "message": p.get("message", "")} for p in d["points"]]}), files)


def sweep2(path=None, text=None, var1=None, var2=None, lo1=None, hi1=None, lo2=None, hi2=None, n=9, metric="pm_deg",
           values=None, process=None, tag="sweep2") -> dict:
    """两个变量的网格，记录一个指标（看“哪个区域有解”，给粗扫描定范围）。"""
    try:
        from . import sweep as SW
        nl, proc, src = _load(path, text, process)
        if not var1 or not var2:
            return fail("要给两个变量 var1、var2")
        v1 = _values_1d(nl, var1, None, _num(lo1), _num(hi1), n, None)
        v2 = _values_1d(nl, var2, None, _num(lo2), _num(hi2), n, None)
        g = SW.sweep2(nl, var1, v1, var2, v2, metric=metric, process=proc, base=_vals(nl, values))
    except Exception as ex:                                      # noqa: BLE001
        return fail(f"{type(ex).__name__}: {ex}")
    d = g.to_dict()
    d["meta"] = _meta("sweep2", nl, src, proc)
    d["circuit"] = _circuit(nl, _vals(nl, values), proc)
    files = {"json": _save(f"{tag}.json", d)}
    return _ok(f"【{nl.title}】二维扫描（网表 {src}）\n" + g.text(), _round(d), files)


# ---------------------------------------------------------------- 灵敏度（偏置 ↔ 小信号）
def sensitivity(path=None, text=None, values=None, process=None, names=None, metrics=None, tag="sensitivity") -> dict:
    """大信号偏置与小信号的相互影响：每只管子的 gm/gds 对 Vgs/Vds/Vsb 的灵敏度、节点电压对偏置源的灵敏度、
    直流增益对每只管子 gm/gds 的弹性、各项指标对设计变量的灵敏度、偏置窗口。"""
    try:
        import numpy as np
        from . import bias as B
        from . import mna as M
        from .units import eng
        nl, proc, src = _load(path, text, process)
        values = {k: float(v) for k, v in {**nl.params, **_vals(nl, values)}.items()}
        r = MT.analyze(nl, values, proc, bias_windows=True)
        if not r.ok:
            return _ok("直流不收敛，没法算灵敏度：\n" + r.summary(), {"ok_dc": False})
        circ = nl.resolve(values, proc)
        dev = B.device_sensitivity(circ, r.dc, proc)
        dcs = B.dc_sensitivity(r.dc)
        sens = B.metric_sensitivities(nl, names=names, values=values, process=proc, metrics=metrics or B.DEFAULT_METRICS)
        L = [f"【{nl.title}】偏置 ↔ 小信号（网表 {src}；全部在当前工作点上算）", "", B.sensitivity_text(sens), "",
             "器件：gm、gds 对偏置的对数灵敏度（1/V；平方律对照：∂ln gm/∂Vgs = 1/Vov）：",
             "  器件   区域    Vov     gm        gds       ∂ln gm/∂Vgs  ∂ln gm/∂Vds  ∂ln gds/∂Vds"]
        rcn = {"saturation": "饱和", "triode": "线性", "cutoff": "截止"}
        for row in dev:
            f = lambda k, w="8.2f": ("%" + w) % row[k] if row.get(k) is not None else "       —"   # noqa: E731
            L.append(f"  {row['name']:<6}{rcn.get(row['region'], row['region']):<6}{row['vov']:7.3f}"
                     f"{eng(row['gm'], 'S'):>9}{eng(row['gds'], 'S'):>10}  {f('dln_gm_dvgs')}     {f('dln_gm_dvds')}     {f('dln_gds_dvds')}")
        out_n = (r.setup.get("output") or [None])[0]
        outs = [(out_n, 1.0)] if out_n else []
        src0 = r.setup.get("noninverting") or r.setup.get("inverting")
        if outs and src0:
            Lm = M.Mna(circ).stamp(r.dc.ops)
            el = B.gain_elasticities(Lm, r.dc.ops, outs, src0)
            L += ["", f"直流增益对每只管子小信号参数的弹性 E = ∂ln|A|/∂ln p（+1 放大管，−1 它的 ro 提供全部输出电阻；"
                  f"这里是从 {src0} 单端驱动算的，差分对的两只管子会分摊）："]
            for row in el["devices"]:
                L.append(f"  {row['name']:<6} gm {row.get('gm', 0):+6.2f}   gds {row.get('gds', 0):+6.2f}   gmb {row.get('gmb', 0):+6.2f}")
        L += ["", "节点电压对偏置源的灵敏度（源变 1 单位，节点变多少）："]
        for name, s in dcs.items():
            top = sorted(s["nodes"].items(), key=lambda kv: -abs(kv[1]))[:4]
            L.append(f"  {name}（{s['unit']}）：" + "，".join(f"{n} {v:+.3g}" for n, v in top if abs(v) > 1e-6))
        L += ["", B.windows_text(r.bias_windows)]
        data = {"device": dev, "dc": dcs, "metric_sensitivity": sens, "elasticity": el if (outs and src0) else None,
                "bias_windows": r.bias_windows, "values": values, "meta": _meta("sensitivity", nl, src, proc)}
        data["circuit"] = _circuit(nl, values, proc)
        files = {"json": _save(f"{tag}.json", data)}
        return _ok("\n".join(L), _round(data), files)
    except Exception as ex:                                      # noqa: BLE001
        return fail(f"{type(ex).__name__}: {ex}\n{traceback.format_exc()[-600:]}")


# ---------------------------------------------------------------- 优化
def optimize(path=None, text=None, goals=None, variables=None, bounds=None, values=None, constraints=None, n_scan=200,
             n_seeds=3, max_iter=40, time_budget=120.0, process=None, seed=0, locked=None, tag="optimize") -> dict:
    """迭代调参：拉丁超立方粗扫描（丢弃不可行点、统计失败原因）→ 偏置自愈 → 从最好的几个起点做 LM 迭代。

    ``values`` 里锁定的变量（网表里 lock，或调用方说“这个固定”）不会被优化；``goals`` 覆盖网表里的 .goals。
    """
    try:
        from . import optimize as OP
        nl, proc, src = _load(path, text, process)
        for n in (locked or []):
            v = nl.variables.get(nl.canon(n))
            if v is not None:
                v.locked = True
        res = OP.optimize(nl, goals=goals, variables=variables, bounds=bounds, constraints=constraints, base=_vals(nl, values), n_scan=n_scan,
                          n_seeds=n_seeds, max_iter=max_iter, time_budget=time_budget, process=proc, seed=seed)
    except Exception as ex:                                      # noqa: BLE001
        return fail(f"{type(ex).__name__}: {ex}")
    d = res.to_dict(include_scan=True)
    d["circuit"] = _circuit(nl, res.all_values, proc)
    d["meta"] = _meta("optimize", nl, src, proc)
    files = {"json": _save(f"{tag}.json", d)}
    an = d.pop("analysis", {})
    data = _round({k: v for k, v in d.items() if k != "scan"})
    data["metrics"] = an.get("metrics")
    data["goals_result"] = an.get("goals")
    data["warnings"] = an.get("warnings")
    data["scan_points"] = len(res.scan)
    return _ok(res.text() + f"\n\n（网表 {src}；工艺 {proc.name}；完整结果 {files['json']}）", data, files)


# ---------------------------------------------------------------- Spectre 复核
def spectre(path=None, text=None, values=None, process=None, models="auto", closed=True, analyses=("dc", "ac", "stb", "noise", "tran"),
            tran_ns=200.0, tag=None) -> dict:
    """导出 Spectre 网表，放到虚拟机里跑（普通账号），取回结果与引擎逐项对照。``models="smic"`` 用 PDK 的 n18/p18，
    ``"level1"`` 用引擎的一级模型（只验证数值方法）。虚拟机没开会按需无界面启动。"""
    try:
        from . import spectre as SP
        from . import vmware as VM
        from . import compare as CP
        nl, proc, src = _load(path, text, process)
        cfg = VM.load_config()
        tag = tag or ("spec_" + time.strftime("%H%M%S"))
        txt, info = SP.export(nl, _vals(nl, values), proc, cfg=cfg, models=models, closed=closed, analyses=analyses, tran_ns=tran_ns)
        net = os.path.join(out_dir(), f"{tag}.scs")
        with open(net, "w", encoding="utf-8") as f:
            f.write(txt)
        r = MT.analyze(nl, _vals(nl, values), proc)
        res = SP.run(txt, tag=tag, info=info)
    except Exception as ex:                                      # noqa: BLE001
        hint = "虚拟机通道的问题（没配置、没开机、vmrun 失败）：原样告诉用户，不要反复重试；引擎的结果仍然可用。"
        return fail(f"{type(ex).__name__}: {ex}", hint)
    files = {"netlist": net, "raw_dir": res.raw_dir, "log": res.files.get("spectre.log", "")}
    if not res.ok:
        return fail(f"Spectre 没跑成（返回 {res.rc}）：{'；'.join(res.errors[:4]) or res.log[-300:]}", "把 Spectre 的报错给用户看；"
                    "多半是模型名、语法或虚拟机环境的问题。")
    rows = CP.compare(r, res) if (res.ac or res.stb or res.dc) else []
    text = CP.text(rows, f"{nl.title}：引擎（{proc.name}）vs Spectre（{info['models']}）")
    if info.get("warnings"):
        text += "\n\n导出说明：" + "；".join(info["warnings"])
    if res.warnings:
        text += "\nSpectre 警告：" + "；".join(w[:160] for w in res.warnings[:4])
    worst = {}
    for row in rows:
        e = row.err
        if e is None:
            continue
        g = worst.setdefault(row.group, {"err": 0.0, "item": ""})
        if e > g["err"]:
            g["err"], g["item"] = e, row.item
    text += "\n\n各组最大相对误差：" + "；".join(f"{g} {v['err'] * 100:.2f}%（{v['item']}）" for g, v in worst.items())
    text += f"\n\n（网表 {net}；Spectre 原始结果 {res.raw_dir}；用时 {res.elapsed:.0f} s）"
    data = _round({"rows": [{"group": x.group, "item": x.item, "engine": x.engine, "spectre": x.spectre, "unit": x.unit,
                             "err": x.err} for x in rows], "worst": worst, "models": info["models"], "elapsed_s": res.elapsed,
                   "engine_metrics": r.metrics, "spectre_margin": {k: (v[0] if hasattr(v, "__len__") else v) for k, v in (res.info.get("margin") or {}).items() if "Margin" in k and "Info" not in k}})
    data["meta"] = {"kind": "spectre", "title": nl.title, "path": src, "process": proc.name, "models": info["models"],
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"), "values": _vals(nl, values), "netlist": net, "raw_dir": res.raw_dir}
    data["circuit"] = _circuit(nl, _vals(nl, values), proc)
    files["json"] = _save(f"{tag}_compare.json", data)
    return _ok(text, data, files)


# ---------------------------------------------------------------- PDK 提取
def calibrate(types=("nmos", "pmos"), jobs=4, l_list=None) -> dict:
    """用虚拟机里的 Spectre 跑一批单管，把 PDK 模型拟合成引擎工艺卡 process/smic018_tt.json（约 4 分钟）。"""
    try:
        from . import calibrate as C
        results = []
        for t in types:
            results.append(C.calibrate_type(t, {**_vm_defaults(), **_vm_cfg()}, l_list=l_list or C.L_LIST_UM, jobs=jobs))
        proc = C.build_process(results, _vm_cfg())
        os.makedirs(P.PROCESS_DIR, exist_ok=True)
        path = os.path.join(P.PROCESS_DIR, proc.name + ".json")
        proc.save(path)
    except Exception as ex:                                      # noqa: BLE001
        return fail(f"{type(ex).__name__}: {ex}", "虚拟机通道的问题：原样告诉用户，不要反复重试。")
    text = "\n".join(r.table() for r in results) + f"\n\n已写入 {path}\n" + "\n".join("- " + n for n in proc.notes)
    return _ok(text, {"path": path, "notes": proc.notes, "rows": [[r.__dict__ for r in x.rows] for x in results]})


def _vm_cfg():
    from . import vmware as VM
    return VM.load_config()


# ---------------------------------------------------------------- 步进设计循环
def loop_reset(path=None, text=None, goals=None, values=None, locked=None, bounds=None, process=None, note="") -> dict:
    """开一个步进循环会话：目标、可动变量、范围、起点写进 out/cmoslab/loop/iterations.json，浮窗从这份历史取数。"""
    from . import loop as LP
    from .units import parse_value as _pv
    return LP.loop_reset(path, text, goals, values, locked,
                         {k: (_pv(v) if isinstance(v, str) else v) for k, v in (bounds or {}).items()}
                         if bounds else None, process, note)


def iterate(path=None, text=None, goals=None, values=None, locked=None, bounds=None, apply=False, step=0.15,
            process=None, note="", fast=False) -> dict:
    """循环的一步：分析当前数值 → 判定目标 → 按灵敏度给出下一组建议数值（apply=true 直接采纳）。
    values 缺省沿用上一轮；每一步的历史都会落盘，浮窗实时更新。"""
    from . import loop as LP
    from .units import parse_value as _pv
    return LP.iterate(path, text, goals, values, locked,
                      {k: (_pv(v) if isinstance(v, str) else v) for k, v in (bounds or {}).items()}
                      if bounds else None, bool(apply), float(step), process, note, bool(fast))


def loop_server(action: str = "start") -> dict:
    """浮窗的 localhost 服务（伺服 out/cmoslab/loop/，loop.html 每 1 s 轮询迭代历史）。"""
    from . import loop as LP
    return LP.loop_server(action)


# ---------------------------------------------------------------- 虚拟机查看与操作
def vm(action: str = "status", command: str = "") -> dict:
    """查看与操作虚拟机：status（状态）/ start（无界面启动）/ screenshot（客户机截屏拉回本地，供助手查看）/
    exec（执行一段 shell，返回输出）/ ocean（跑一段 OCEAN 脚本）/ view（生成自动刷新的 vmview.html 浮窗页面）。
    只用配置里的普通账号，只在 guest_dir 下写文件，不自动关机。"""
    from . import vmware as VMW
    try:
        vmw = VMW.Vmware()
    except Exception as ex:                                          # noqa: BLE001
        return fail(f"{ex}", "虚拟机通道没配置：把 config/cadence.local.json 配好（user/password/vmx），不要把密码写进对话。")
    g = vmw.guest_dir
    out_d = os.path.join(out_dir(), "vm")
    os.makedirs(out_d, exist_ok=True)
    try:
        if action == "status":
            running = vmw.is_running()
            text = (f"虚拟机 {'运行中' if running else '未开机'}，VMware Tools：{vmw.tools_state() if running else '（未开机）'}，"
                    f"客户机目录 {g}，账号 {vmw.cfg['user']}。")
            return _ok(text, {"running": running})
        if action == "start":
            state = vmw.ensure_running()
            return _ok(f"虚拟机状态：{state}。", {"state": state})
        if action == "screenshot":
            vmw.ensure_running()
            rc, log = vmw.shell("command -v import; command -v convert; command -v xwd", timeout=30)
            has_import, has_conv, has_xwd = "/import" in log, "/convert" in log, "/xwd" in log
            if not has_import and not (has_xwd and has_conv):
                return fail(f"客户机里没有截屏工具（探测：{log.strip()[:200]}）。"
                            "装 ImageMagick（import 或 xwd+convert）后重试；或用宿主的 computer-use 插件直接看 VMware 窗口。",
                            "虚拟机里装包需要 root 权限：告诉用户手动安装，不要尝试用 root 登录。")
            tag = time.strftime("%H%M%S")
            png = f"{g}/_screen_{tag}.png"
            shoot = (f'import -window root {png}' if has_import else f'xwd -root -silent | convert xwd:- {png}')
            # 图形会话的 DISPLAY / XAUTHORITY 从会话进程的环境里找（gdm 登录的 cookie 在 /run/gdm/auth-for-*/database）
            body = (
                'au=$(for p in /proc/[0-9]*; do [ -r "$p/environ" ] || continue; '
                'tr "\\0" "\\n" < "$p/environ" 2>/dev/null | grep -m1 "^XAUTHORITY="; done | head -1 | cut -d= -f2)\n'
                'ds=$(for p in /proc/[0-9]*; do [ -r "$p/environ" ] || continue; '
                'tr "\\0" "\\n" < "$p/environ" 2>/dev/null | grep -m1 "^DISPLAY="; done | sort -u | cut -d= -f2 | tr "\\n" " ")\n'
                '[ -z "$au" ] && au=$(ls /run/gdm/auth-for-*/database 2>/dev/null | head -1)\n'
                '[ -z "$ds" ] && ds=$(ls /tmp/.X11-unix/ 2>/dev/null | sed "s/^X/:/")\n'
                'for d in $ds; do\n'
                f'  DISPLAY="$d" XAUTHORITY="$au" {shoot} >/dev/null 2>&1 && {{ echo "OK $d $au"; exit 0; }}\n'
                'done\n'
                'echo "FAIL au=$au ds=$ds"\n')
            rc, log = vmw.shell(body, timeout=90)
            ok_ln = next((ln for ln in log.splitlines() if ln.startswith("OK")), "")
            if not ok_ln:
                return fail(f"截屏失败：图形会话探不到（{log.strip()[-140:]}）。"
                            "可能是锁屏/没登录图形界面，或 X cookie 不在常规位置；也可以用宿主的 computer-use 插件直接看 VMware 窗口。")
            local = os.path.join(out_d, f"screen_{tag}.png")
            vmw.copy_from(png, local)
            vmw.shell(f"rm -f {png}", timeout=20)
            _write_list(out_d)
            _vm_view(out_d)
            _, disp, au = (ok_ln.split() + ["", "", ""])[:3]
            return _ok(f"截屏已取回（display {disp}）：{local}（{os.path.getsize(local)} 字节）。助手直接查看这张图，"
                       f"看到 VM 界面后决定下一步操作；自动刷新的浮窗页面 {os.path.join(out_d, 'vmview.html')}。",
                       {"png": local, "bytes": os.path.getsize(local)}, {"png": local})
        if action == "exec":
            if not command:
                return fail("要给 command（一段在客户机里执行的 shell）。")
            rc, log = vmw.shell(command, timeout=300)
            return _ok(f"返回码 {rc}：\n```\n{log[-3000:]}\n```", {"rc": rc, "log": log[-3000:]})
        if action == "ocean":
            if not command:
                return fail("要给 command（OCEAN 脚本正文，多行也可以）。")
            name = f"ocn_{uuid.uuid4().hex[:6]}.ocn"
            vmw.push_text(name, command.strip() + "\n")
            rc, log = vmw.shell(f"cd {g} && timeout 280 ocean -nograph -replay {g}/{name} 2>&1 | tail -60", timeout=300)
            return _ok(f"OCEAN 返回码 {rc}：\n```\n{log[-3000:]}\n```", {"rc": rc, "log": log[-3000:]})
        if action == "view":
            _write_list(out_d)
            _vm_view(out_d)
            return _ok(f"浮窗页面已生成：{os.path.join(out_d, 'vmview.html')}（浏览器打开，每 2 s 自动刷新最新截屏；"
                       f"先用 cmos_vm action=screenshot 取一张图）。", {"dir": out_d})
        return fail(f"没有这个 action：{action!r}（status / start / screenshot / exec / ocean / view）")
    except Exception as ex:                                          # noqa: BLE001
        return fail(f"{type(ex).__name__}: {ex}", "虚拟机通道问题（没配置/没开机/vmrun 失败）：原样告诉用户，不要反复重试。")


def _write_list(out_d: str):
    """list.json：最新的截屏文件名（vmview.html 轮询它）。"""
    shots = sorted(f for f in os.listdir(out_d) if f.startswith("screen_") and f.endswith(".png"))
    with open(os.path.join(out_d, "list.json"), "w", encoding="utf-8") as f:
        json.dump({"latest": shots[-1] if shots else None}, f)


def _vm_view(out_d: str):
    """vmview.html：轮询显示最新的截屏。"""
    html = ("<!doctype html>\n<html lang=\"zh-CN\" data-zcode-design>\n<head>\n<meta charset=\"utf-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n<title>虚拟机画面 · CMOS Studio</title>\n"
            "<style>body{margin:0;padding:16px;font:14px/1.5 'Segoe UI','Microsoft YaHei UI',sans-serif;color:#171717;background:#fafafa}\n"
            "h1{font-size:1.1rem;margin:0 0 8px}.m{color:#5c5c5c;font-size:.8rem}\n"
            "img{max-width:100%;box-shadow:0 0 0 1px rgba(0,0,0,.14);border-radius:8px;background:#fff}</style>\n</head>\n<body>\n"
            "<h1>虚拟机画面（每 2 秒刷新）</h1>\n<p class=\"m\">先运行 cmos_vm action=screenshot 才有新画面；"
            "本页轮询同目录里最新的 screen_*.png。</p>\n<img id=\"scr\" alt=\"虚拟机截屏\">\n<script>\n"
            "function tick(){fetch('list.json',{cache:'no-store'}).then(r=>r.json()).then(d=>{if(d.latest)document.getElementById('scr').src=d.latest+'?t='+Date.now();})\n"
            ".catch(()=>{});}\ntick();setInterval(tick,2000);\n</script>\n</body>\n</html>\n")
    with open(os.path.join(out_d, "vmview.html"), "w", encoding="utf-8", newline="\n") as f:
        f.write(html)


def _vm_defaults():
    from . import vmware as VM
    return dict(VM.DEFAULTS)


def vars_table(nl) -> list:
    """可调变量表（面板里可编辑的那张）：名字、当前值、范围、对数/线性、锁定、单位。"""
    out = []
    for name, v in nl.variables.items():
        out.append({"name": v.name, "value": v.value, "lo": v.lo, "hi": v.hi, "log": bool(v.log), "locked": bool(v.locked),
                    "unit": v.unit or "", "label": v.label or v.name})
    return out


# ---------------------------------------------------------------- 后台任务
_JOBS: dict = {}
_LOCK = threading.Lock()


def start_job(kind: str, fn, *args, **kw) -> dict:
    """把一个耗时的调用放进后台线程，立刻返回任务号。结果同时写到 out/cmoslab/jobs/<任务号>.json。"""
    jid = time.strftime("%H%M%S") + "_" + uuid.uuid4().hex[:6]
    job = {"id": jid, "kind": kind, "status": "running", "started": time.time(), "elapsed": 0.0, "log": [], "pid": os.getpid()}
    with _LOCK:
        _JOBS[jid] = job

    def run():
        t0 = time.time()
        try:
            out = fn(*args, **kw)
            job["result"] = out
            job["status"] = "done" if out.get("ok", True) else "error"
        except Exception as ex:                                  # noqa: BLE001
            job["result"] = fail(f"{type(ex).__name__}: {ex}\n{traceback.format_exc()[-500:]}")
            job["status"] = "error"
        job["elapsed"] = time.time() - t0
        job["log"].append(f"{job['status']}，用时 {job['elapsed']:.0f} s")
        _save_job(job)

    _save_job(job)                                               # 开跑就落盘：中途中断也能查到痕迹
    threading.Thread(target=run, daemon=True).start()
    data = {"job": jid, "status": "running"}
    text = f"已在后台开始（任务号 {jid}）。稍等后用 cmos_job 查询：job_id = {jid}。"
    return _ok(text, data)


def _save_job(job: dict):
    try:
        with open(os.path.join(out_dir(), "jobs", f"{job['id']}.json"), "w", encoding="utf-8") as f:
            json.dump(MT._jsonable(job), f, ensure_ascii=False, default=_jd)
    except Exception:                                           # noqa: BLE001
        pass


def job(job_id: str) -> dict:
    """查后台任务：running / done / error。完成了就把结果文本原样给出。"""
    with _LOCK:
        j = _JOBS.get(job_id)
    if j is None:
        p = os.path.join(out_dir(), "jobs", f"{job_id}.json")
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as f:
                    j = json.load(f)
            except Exception:                                   # noqa: BLE001
                j = None
    if j is None:
        return fail(f"没有任务 {job_id!r}。任务跑在插件的后台线程里：服务退出时还没跑完的任务就没了，"
                    f"需要重新发起；跑完的结果在 {os.path.join(out_dir(), 'jobs')} 里能一直查到。")
    if j["status"] == "running":
        if j.get("pid") != os.getpid():                         # 从文件里读到的 running：是上一次服务退出时被中断的
            return fail(f"任务 {job_id}（{j['kind']}）没有跑完：插件服务在它运行时退出过（{(time.time() - j['started']) / 60:.0f} 分钟前开始）。"
                        f"重新发起即可（cmos_jobs 列出当前在跑的任务）。")
        return _ok(f"任务 {job_id}（{j['kind']}）还在跑，已用 {time.time() - j['started']:.0f} s。", {"job": job_id, "status": "running"})
    res = j.get("result") or {}
    return {"ok": res.get("ok", False), "text": f"任务 {job_id}（{j['kind']}）{j['status']}，用时 {j.get('elapsed', 0):.0f} s：\n\n" + res.get("text", ""),
            "data": {"job": job_id, "status": j["status"], **(res.get("data") or {})}, "files": res.get("files") or {}}


def job_list() -> list:
    with _LOCK:
        items = list(_JOBS.items())
    out = []
    for k, v in items:
        d = dict(id=k, kind=v["kind"], status=v["status"])
        d["elapsed"] = v["elapsed"] if v["status"] != "running" else time.time() - v["started"]   # 跑完的记用时，在跑的记已用
        out.append(d)
    return out


# ---------------------------------------------------------------- 命令行
def _kv(items: list, nl=None) -> dict:
    """把 ["name=10u", …] 解析成 {name: 值}；值可以带 SPICE 单位后缀。"""
    from .units import parse_value
    out = {}
    for s in items or []:
        k, _, v = s.partition("=")
        if not _:
            raise ValueError(f"参数要写成 name=value，收到 {s!r}")
        out[nl.canon(k.strip()) if nl is not None else k.strip().lower()] = parse_value(v.strip())
    return out


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="cmoslab", description="CMOS 电路分析 / 调参工具流（命令行入口；平时通过 ZCode 插件在聊天里用）")
    ap.add_argument("cmd", choices=["status", "describe", "analyze", "sweep", "sweep2", "sensitivity", "optimize", "spectre"])
    ap.add_argument("path", nargs="?", help="网表路径（相对工作区，或插件的 examples/）")
    ap.add_argument("--process", help="工艺卡名（textbook18 / smic018_tt / …）")
    ap.add_argument("--set", action="append", default=[], help="参数=值（可重复），覆盖网表默认值，值可带单位：--set cc=2p")
    ap.add_argument("--lock", action="append", default=[], help="优化时锁定这个变量（可重复）")
    ap.add_argument("--var", help="扫描的变量")
    ap.add_argument("--var2", help="二维扫描的第二个变量")
    from .units import parse_value
    ap.add_argument("--lo", type=parse_value, help="扫描范围（可带单位：0.3p）")
    ap.add_argument("--hi", type=parse_value)
    ap.add_argument("--n", type=int, default=21)
    ap.add_argument("--metric", default="pm_deg")
    ap.add_argument("--goals", help='优化目标，分号分隔："pm_deg >= 60; gain_db >= 60"')
    ap.add_argument("--variables", help="只优化这些变量（逗号分隔）")
    ap.add_argument("--bounds", help='变量范围 JSON：{"w6": "50u..1m"}')
    ap.add_argument("--n-scan", type=int, default=200)
    ap.add_argument("--budget", type=float, default=120.0, help="优化时间预算（秒）")
    ap.add_argument("--models", default="auto", help="spectre：auto / smic / level1")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    nl = None
    if a.cmd != "status":
        try:
            nl, _, _ = _load(a.path, None, a.process)
        except Exception as ex:                                  # noqa: BLE001
            print(f"出错：{ex}")
            return 1
    kw = {"process": a.process} if a.process else {}
    if a.set:
        kw["values"] = _kv(a.set, nl)
    if a.cmd in ("sweep", "sweep2"):
        if not (a.var and a.lo is not None and a.hi is not None):
            print("扫描要给 --var --lo --hi")
            return 1
        if a.cmd == "sweep":
            out = sweep(a.path, variable=a.var, lo=a.lo, hi=a.hi, n=a.n, **kw)
        else:
            out = sweep2(a.path, var1=a.var, lo1=a.lo, hi1=a.hi, var2=a.var2, lo2=a.lo, hi2=a.hi, n=a.n, metric=a.metric, **kw)
    elif a.cmd == "optimize":
        bounds = None
        if a.bounds:
            from .units import parse_value
            bounds = {k: [parse_value(x) for x in v.split("..")] for k, v in json.loads(a.bounds).items()}
        out = optimize(a.path, goals=[g.strip() for g in a.goals.split(";") if g.strip()] if a.goals else None,
                       variables=[g.strip() for g in a.variables.split(",")] if a.variables else None, bounds=bounds,
                       n_scan=a.n_scan, time_budget=a.budget, locked=a.lock or None, **kw)
    elif a.cmd == "spectre":
        out = spectre(a.path, models=a.models, **kw)
    elif a.cmd == "status":
        out = status()
    else:
        out = globals()[a.cmd](a.path, **kw)
    print(out["text"])
    if out.get("files"):
        print("\n文件：", out["files"])
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
