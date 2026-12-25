"""Spectre 桥：把网表导出成 Spectre 格式，经 VMware 在虚拟机里运行，取回 PSF 结果并与引擎对照。

两种模型来源：
* ``models="smic"``：用虚拟机里的 SMIC 0.18 模型库（n18 / p18），这是真实的 PDK；
* ``models="level1"``：把 cmoslab 的一级模型参数写成 Spectre 的 level=1 模型卡。商业仿真器跑同一套方程，
  用来验证本引擎的数值（直流、小信号、极点、噪声、阶跃）而不是验证模型本身。

两种接法：
* ``closed=True``（默认）：按引擎的反馈闭合方式接成闭环——反相输入由 压控电压源 E + β·输出 驱动，串一个 iprobe。
  Spectre 的 stb 分析在 iprobe 处断环求环路增益；ac / noise / tran 得到的是闭环响应。
* ``closed=False``：各输入都由独立源驱动，ac 得到开环增益 A(s)。
"""
from __future__ import annotations

import math
import os
import re
import time
from dataclasses import dataclass, field

import numpy as np

from . import ac as AC
from . import dc as DC
from . import mna as M
from . import metrics as MT
from . import process as P
from .netlist import GROUND
from .units import eng

EPS_OX = 3.4538e-11          # F/m，SiO₂ 介电常数 × 真空介电常数


# ---------------------------------------------------------------- 导出
def _ident(name: str) -> str:
    """Spectre 的实例名：字母开头，只留字母数字下划线。"""
    s = re.sub(r"[^A-Za-z0-9_]", "_", name)
    if not s or not s[0].isalpha():
        s = "X" + s
    return s


def _node(name: str, used: dict) -> str:
    if name == GROUND:
        return "0"
    s = re.sub(r"[^A-Za-z0-9_]", "_", name)
    if not s or s[0].isdigit():
        s = "n_" + s
    if s == "0":
        return "0"
    used.setdefault(s, set()).add(name)
    return s


def _v(x: float) -> str:
    return repr(float(x))


def level1_models(process, circ, cfg: dict, ops=None) -> tuple[str, dict, list]:
    """把一级模型参数写成 Spectre mos1 模型卡。λ 与 L 有关，所以每个 (类型, L) 一张卡。

    给了 ``ops``（主工作点上各管子的参数，与 ``circ.moses`` 对齐）时改成**每管一张卡**，让 Spectre 在这个工作点上
    与引擎的小信号模型逐项相等，对照才是在检验分析流程而不是模型变体：
    * 电容关掉（capmod=0）：Spectre mos1 的 Meyer 变体饱和区给 Cgs = 0.40·Cox、Cgd = 0.267·Cox，
      教科书/本引擎是 2/3 和 0；电容由 :func:`export` 按工作点写成固定电容；
    * 闪烁系数按器件换算：Spectre 是 kf·Id^af/(f·Cox·W·L)，引擎是 kf·gm²/(f·Cox·W·L)，
      取 af = 1、kf_器件 = kf·gm²/Id；热噪声两边都是 4kT·(2/3·gm + gds)，不用动。
    """
    lines, names, warned = [], {}, set()
    per_dev = ops is not None and len(ops) == len(circ.moses)
    if per_dev and any(abs(process.model(t).af - 1.0) > 1e-9 for t in ("nmos", "pmos")):
        warned.add("闪烁噪声频率指数 af ≠ 1：Spectre mos1 只有 1/f，噪声对照会有偏差")
    for type_ in ("nmos", "pmos"):
        m = process.model(type_)
        for mos in [x for x in circ.moses if x.type == type_]:
            L = mos.l
            tag = ("%g" % (L * 1e6)).replace(".", "p")
            name = f"{type_}_l1_{tag}" + (f"_{_ident(mos.name)}" if per_dev else "")
            tox = EPS_OX / m.cox
            lam = m.lambda_at(L)
            vto = m.vth0 if type_ == "nmos" else -m.vth0            # Spectre 的 PMOS 阈值写成负数
            p = [f"vto={_v(vto)} kp={_v(m.kp)} tox={_v(tox)} gamma={_v(m.gamma)} phi={_v(m.phi)} lambda={_v(lam)} theta={_v(m.theta)}",
                 f"cj={_v(m.cj)} mj={_v(m.mj)} pb={_v(m.pb)} cjsw={_v(m.cjsw)} mjsw={_v(m.mjsw)}"]
            if per_dev:
                o = ops[circ.moses.index(mos)]
                kf = m.kf * o.gm * o.gm / o.id if (m.kf and o.id > 0.0) else 0.0
                p += [f"capmod=0 cgso=0 cgdo=0 cgbo=0 ld={_v(m.ld)}", f"kf={_v(kf)} af=1.0"]
                names[mos.name.lower()] = name
            else:
                p += [f"capmod=meyer cgso={_v(m.cgso)} cgdo={_v(m.cgdo)} cgbo={_v(m.cgbo)} ld={_v(m.ld)}",
                      f"kf={_v(m.kf)} af={_v(m.af)}"]
                names[(type_, L)] = name
            lines.append(f'model {name} mos1 type={"n" if type_ == "nmos" else "p"}  ' + "  ".join(p))
    return "\n".join(lines) + "\n", names, sorted(warned)


def export(nl, values=None, process=None, *, cfg: dict | None = None, models="auto", closed=True,
           analyses=("dc", "ac", "stb", "noise"), fstart: float = 1e2, fstop: float = 1e10, dec: float = 50,
           overrides=None, beta: float | None = None, tran_ns: float | None = None, step_v: float = 1e-3,
           pdk_parasitics: bool = True,
           title: str = "", save_devices: tuple = ("gm", "gds", "gmbs", "vgs", "vds", "vbs", "vth", "vdsat", "ids", "cgs", "cgd",
                                                    "cgb", "cbd", "cbs", "cgg", "cdd", "css", "ron", "ftype")) -> tuple[str, dict]:
    """生成 Spectre 网表。返回 (网表文本, 说明字典 {warnings, models, inv, noninv, drive, out, dc})。"""
    process = nl.resolve_process(process)
    cfg = cfg or {}
    values0 = {k: float(v) for k, v in {**nl.params, **(values or {})}.items()}
    circ = nl.resolve(values0, process)
    info = {"warnings": [], "title": title or nl.title, "nodes": {}}
    L = [f"// cmos-studio 导出：{info['title']}", "simulator lang=spectre", "global 0"]

    # ---- 模型
    tech = (getattr(process, "tech", "") or "").lower()
    use_smic = models == "smic" or (models == "auto" and tech.startswith("smic"))
    mnames = {}
    if use_smic:
        lib = cfg.get("model_lib")
        if not lib:
            raise ValueError("用 SMIC 模型需要虚拟机配置里的 model_lib（config/cadence.local.json）")
        for sec in cfg.get("model_sections") or ["tt"]:
            L.append(f'include "{lib}" section={sec}')
        mnames = {("nmos", mos.l): cfg.get("nmos", "n18") for mos in circ.moses if mos.type == "nmos"}
        mnames.update({("pmos", mos.l): cfg.get("pmos", "p18") for mos in circ.moses if mos.type == "pmos"})
        info["models"] = "smic"
    elif models in ("auto", "level1"):
        info["models"] = "level1"                                 # 模型卡要等主工作点定下来再写（见下）
    else:
        raise ValueError("models 只能是 auto / smic / level1")

    # ---- 输入、输出、反馈
    ins = [circ.elem(s) for s in circ.inps]
    outs = [o.lower() for o in circ.outs if o.lower() != GROUND]
    if not outs:
        raise ValueError("网表没有 .out")
    d = DC.solve_dc(circ, process)
    ov = dict(overrides or {})
    if circ.cmfb and d.converged:
        ov.update(d.overrides)                               # 共模反馈：Spectre 里没有理想 CMFB，用引擎解出的 drive 值固定
        info["warnings"].append("共模反馈在 Spectre 里用引擎解出的 drive 值代替（固定偏置）")
    inv = noninv = None
    drive = None
    if ins and d.converged:
        Lm = M.Mna(circ).stamp(d.ops)
        h = [Lm.out_value(Lm.solve(0.0, Lm.source_vector(e.name)), [(outs[0], 1.0)], excited=e.name).real for e in ins]
        if len(h) >= 2:
            k = int(np.argmax(h))
            noninv, inv = ins[k], ins[1 - k]
        elif h[0] < 0:
            inv = ins[0]
        else:
            noninv = ins[0]
        drive = noninv or inv
    beta = float(circ.beta if beta is None else beta)
    if closed and inv is None:
        closed = False
        info["warnings"].append("找不到反相输入端：按开环导出")
    info.update(inv=inv.name if inv else None, noninverting=noninv.name if noninv else None, closed=closed, beta=beta,
                drive=drive.name if drive else None, dc=d, outs=outs,
                inv_node=_node(next((n for n in inv.nodes if n.lower() != GROUND), GROUND), {}) if inv else None,
                noninv_node=_node(next((n for n in noninv.nodes if n.lower() != GROUND), GROUND), {}) if noninv else None)
    # 闭环工作点：参考电压 E 与引擎取法一致（有同相端时输出跟随同相端），解出来给 Spectre 当 nodeset，
    # 让两边的直流落在同一个平衡点（闭环电路常有“锁定”的第二个解，冷启动会落到那一个）
    dcl = None
    if closed and inv is not None and d.converged and beta > 0:
        v_ni, kw = None, {}
        if noninv is not None:
            node = next((n.lower() for n in noninv.nodes if n.lower() != GROUND), None)
            v_ni = d.v(node) if node else None
        kw = {"noninv_v": v_ni} if v_ni is not None else {"out_ideal": d.v(outs[0])}
        try:
            dcl = DC.close_loop(circ, process, inv.name, beta, outs, x_open=d.x, **kw)
        except Exception as ex:                              # noqa: BLE001
            info["warnings"].append(f"闭环工作点求不出来（{type(ex).__name__}: {ex}），Spectre 从零初值起算")
            dcl = None
        if dcl is not None and not dcl.converged:
            info["warnings"].append(f"{dcl.message or '闭环直流不收敛'}，Spectre 从零初值起算")
            dcl = None
    info["dc_closed"] = dcl
    if info["models"] == "level1":
        dop = dcl if (dcl is not None and dcl.converged) else d       # 主工作点：有反馈就是闭环工作点
        text, mnames, warned = level1_models(process, circ, cfg, ops=dop.ops if dop.converged else None)
        L.insert(3, text)                                             # 放在 "global 0" 之后
        info["warnings"] += warned
    L.append("")

    # ---- 元件
    used: dict = {}
    for e in circ.elems:
        k = e.kind
        a, b = (list(e.nodes) + ["0", "0"])[:2]
        name = _ident(e.name)
        val = ov.get(e.name.lower(), e.dc) if e.kind in ("V", "I") else None
        if k == "V" and closed and inv is not None and e.name.lower() == inv.name.lower():
            continue                                         # 反相输入：下面单独接反馈
        if k == "V":
            ac_mag = (e.ac or 1.0) if (drive is not None and e.name.lower() == drive.name.lower()) else 0.0
            mag = f" mag={_v(ac_mag)}" if ac_mag else " mag=0"
            ph = f" phase={_v(math.degrees(e.acphase))}" if (ac_mag and e.acphase) else ""
            L.append(f'{name} ({_node(a, used)} {_node(b, used)}) vsource dc={_v(val)}{mag}{ph}')
        elif k == "I":
            L.append(f'{name} ({_node(a, used)} {_node(b, used)}) isource dc={_v(val)} type=dc')
        elif k == "R":
            if e.value == 0:
                L.append(f'{name} ({_node(a, used)} {_node(b, used)}) resistor r=1e-3')
            else:
                L.append(f'{name} ({_node(a, used)} {_node(b, used)}) resistor r={_v(e.value)}')
        elif k == "C":
            if e.value > 0:
                L.append(f'{name} ({_node(a, used)} {_node(b, used)}) capacitor c={_v(e.value)}')
        elif k == "L":
            L.append(f'{name} ({_node(a, used)} {_node(b, used)}) inductor l={_v(max(e.value, 1e-15))}')
        elif k == "E":
            L.append(f"{name} ({_node(a, used)} {_node(b, used)} {_node(e.nodes[2], used)} {_node(e.nodes[3], used)}) vcvs gain={_v(e.gain)}")
        elif k == "G":
            L.append(f"{name} ({_node(a, used)} {_node(b, used)} {_node(e.nodes[2], used)} {_node(e.nodes[3], used)}) vccs gm={_v(e.gain)}")
        elif k in ("F", "H"):
            info["warnings"].append(f"{e.name}（流控源）没有导出")
    for m in circ.moses:
        name = _ident(m.name)
        model = mnames.get(m.name.lower()) or mnames.get((m.type, m.l))
        if model is None:
            model = level1_models(process, circ, cfg)[1].get((m.type, m.l))
        geo = ""
        if info["models"] == "level1":
            mdl = process.model(m.type)
            if mdl.cj > 0 or mdl.cjsw > 0:
                wt = m.w * max(m.nf, 1.0) * max(m.m, 1.0)
                ad = m.ad if m.ad is not None else mdl.ad_w * wt
                as_ = m.as_ if m.as_ is not None else mdl.as_w * wt
                pd = m.pd if m.pd is not None else mdl.pd_w * wt
                ps = m.ps if m.ps is not None else mdl.ps_w * wt
                geo = f" ad={_v(max(ad, 1e-15))} as={_v(max(as_, 1e-15))} pd={_v(max(pd, 1e-15))} ps={_v(max(ps, 1e-15))}"
        if info["models"] == "level1":
            L.append(f'{name} ({_node(m.d, used)} {_node(m.g, used)} {_node(m.s, used)} {_node(m.b, used)}) {model} '
                     f'w={_v(m.w)} l={_v(m.l)} m={_v(max(m.nf, 1.0) * max(m.m, 1.0))}{geo}')
        else:
            mult = f" m={_v(m.m)}" if m.m != 1 else ""
            wtot = m.w * max(m.nf, 1.0)                          # 引擎的 w 是单指宽度，Spectre 的 w 是总宽度
            geo = ""
            if pdk_parasitics:
                from .calibrate import pdk_geometry
                gd = pdk_geometry(wtot, max(m.nf, 1.0))         # 裸模型没有结面积：按 PDK 子电路（n18_ckt）的默认值补上，网表自己给了的优先
                geo = "".join(f" {k}={_v(max(getattr(m, k2) if getattr(m, k2, None) is not None else gd[k], 1e-15))}"
                              for k, k2 in (("ad", "ad"), ("as", "as_"), ("pd", "pd"), ("ps", "ps")))
            L.append(f'{name} ({_node(m.d, used)} {_node(m.g, used)} {_node(m.s, used)} {_node(m.b, used)}) {model} '
                     f'w={_v(wtot)} l={_v(m.l)} nf={_v(m.nf)}{mult}{geo}')
    if info["models"] == "level1" and dcl is not None and dcl.converged and any(k.lower() in mnames for k in [m.name for m in circ.moses]):
        # 引擎在（闭环）工作点上算出的电容，作为固定电容交给 Spectre：见 level1_models 的说明
        nc = 0
        for m, o in zip(circ.moses, dcl.ops):
            for suf, (a, b), c in (("GS", (m.g, m.s), o.cgs), ("GD", (m.g, m.d), o.cgd), ("GB", (m.g, m.b), o.cgb),
                                   ("BD", (m.b, m.d), o.cdb), ("BS", (m.b, m.s), o.csb)):
                if c > 1e-18 and a != b:
                    L.append(f'C{_ident(m.name)}_{suf} ({_node(a, used)} {_node(b, used)}) capacitor c={_v(c)}')
                    nc += 1
        info["fixed_caps"] = nc
        if nc:
            info["warnings"].append("level1 对照：用工作点上的固定电容代替 mos1 的 Meyer 变体、闪烁系数按器件换算；"
                                    "小信号逐项相等，大信号瞬态不具可比性")
    if closed and inv is not None:
        g = _node(next(n for n in inv.nodes if n.lower() != GROUND), used)
        inn_x, e_node = g + "_x", g + "_e"
        ctrl = " ".join(_node(o, used) for o in (outs[:2] if len(outs) >= 2 else [outs[0], GROUND]))
        val = ov.get(inv.name.lower(), inv.dc)
        if dcl is not None:
            val = dcl.closed_loop["ref"]                       # 反相端 = E + β·v(out)，E 让闭环输出跟随同相端
        L.append(f'VINNFB ({e_node} 0) vsource dc={_v(val)} mag=0')
        L.append(f'EFB ({inn_x} {e_node} {ctrl}) vcvs gain={_v(beta)}')
        L.append(f'STBPRB ({inn_x} {g}) iprobe')
        if dcl is not None:
            L.append("nodeset " + " ".join(f"{_node(n, used)}={_v(dcl.v(n))}" for n in circ.nodes if n.lower() != GROUND))
    info["nodes"] = {k: sorted(v) for k, v in used.items()}
    L.append("")

    # ---- 分析
    analyses = [a.lower() for a in analyses]

    L.append("saveOptions options save=allpub")
    if "dc" in analyses or "ac" in analyses or "stb" in analyses or "noise" in analyses:
        L.append("dcOp dc oppoint=rawfile")
        L.append("dcOpInfo info what=oppoint where=rawfile")
    if "ac" in analyses:
        L.append(f"acOp ac start={_v(fstart)} stop={_v(fstop)} dec={_v(dec)}")
    if "stb" in analyses and closed:
        L.append(f"stbOp stb probe=STBPRB start={_v(fstart)} stop={_v(fstop)} dec={_v(dec)}")
    if "noise" in analyses:
        o = " ".join(_node(x, used) for x in (outs[:2] if len(outs) >= 2 else [outs[0], GROUND]))
        ip = f" iprobe={_ident(drive.name)}" if (closed and drive is not None and drive is not inv) else ""
        L.append(f"noiseOp ({o}) noise start={_v(fstart)} stop={_v(fstop)} dec={_v(dec)}{ip}")
    if "tran" in analyses and drive is not None:
        v0 = ov.get(drive.name.lower(), drive.dc)
        amp = step_v if drive is not inv else -step_v
        name = _ident(drive.name)
        L = [ln for ln in L if not ln.startswith(name + " (")]           # 交流激励（mag）和瞬态阶跃（pwl）同时保留
        L.append(f'{name} ({_node(next(n for n in drive.nodes if n.lower() != GROUND), used)} 0) vsource '
                 f'dc={_v(v0)} mag={_v(drive.ac or 1.0)} type=pwl wave=[0 {_v(v0)} 1e-09 {_v(v0)} 1.001e-09 {_v(v0 + amp)}]')
        info["tran_amp"] = amp
        total = float(tran_ns or 200) * 1e-9
        L.append(f"tranOp tran stop={_v(total)} errpreset=moderate maxstep={_v(total / 10000)}")
    info["analyses"] = analyses
    info["elements"] = len(circ.elems) + len(circ.moses)
    return "\n".join(L) + "\n", info


# ---------------------------------------------------------------- 运行
@dataclass
class SpectreResult:
    netlist: str = ""
    tag: str = ""
    ok: bool = False
    rc: int = -1
    log: str = ""
    elapsed: float = 0.0
    raw_dir: str = ""
    files: dict = field(default_factory=dict)
    dc: dict = field(default_factory=dict)          # {节点: V}
    op: dict = field(default_factory=dict)          # {器件: {参数: 值}}
    ac: dict = field(default_factory=dict)          # {"freq": array, "nodes": {名: complex array}, "i": {名: array}}
    stb: dict = field(default_factory=dict)         # {"freq": array, "loopGain": complex array}
    noise: dict = field(default_factory=dict)       # {"freq", "out" (V²/Hz), "in"}
    tran: dict = field(default_factory=dict)        # {"time", "nodes": {}}
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    info: dict = field(default_factory=dict)


def parse_log(log: str) -> tuple[list, list]:
    """从 Spectre 日志里挑出错误和警告。"""
    errs, warns = [], []
    for ln in log.splitlines():
        s = ln.strip()
        low = s.lower()
        if re.match(r'"(.+)"\s+\d+:?\s*', s) or low.startswith("error") or "error (" in low:
            errs.append(s)
        elif low.startswith("warn") or "warning (" in low:
            warns.append(s)
    return errs[:20], warns[:20]


_LINE = re.compile(r'^\s*"((?:[^"\\]|\\.)*)"\s*(.*)$')
_CPLX = re.compile(r'^\(\s*([-+0-9.eE]+)\s+([-+0-9.eE]+)\s*\)')
_REAL = re.compile(r'^([-+0-9.eE]+)')


def _tofloat(tok: str) -> float:
    try:
        return float(tok)
    except ValueError:
        return float("nan")


def parse_psf(path: str) -> dict:
    """PSF ASCII（.dc / .ac / .stb / .noise / .tran）→ {"header", "sweep", "n", "data": {名字: 数组}}。

    VALUE 段每行是 ``"名字" [类型] 值`` 或 ``"名字" [类型] (实部 虚部)``；直流文件带类型标记（"V" / "I"），
    扫参文件每个点以扫参变量开头（如 "freq"），同名再次出现就是新的一点。"""
    try:
        txt = open(path, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        return {}
    if "VALUE" not in txt:
        return {}
    header, section = {}, None
    for ln in txt[:txt.index("VALUE")]:
        if ln.strip() in ("HEADER", "ALIAS", "TYPE", "VALUE", "GROUP"):
            section = ln.strip()
            continue
        m = _LINE.match(ln)
        if section == "HEADER" and m:
            header[m.group(1)] = m.group(2).strip().strip('"')
    names, vals, rows = [], [], []
    i = txt.index("VALUE") + 1
    while i < len(txt):
        ln = txt[i]
        i += 1
        if ln.startswith("END"):
            break
        m = _LINE.match(ln)
        if not m:
            continue
        key, rest = m.group(1), m.group(2).strip()
        if key in names:
            rows.append((names, vals))
            names, vals = [], []
        names.append(key)
        if rest.startswith('"'):                              # 类型标记，跳过
            rest = rest[rest.index('"', 1) + 1:].strip()
        if rest == "(":                                       # 嵌套块（如每个器件的噪声分解）：取最后一个数（合计）
            block = []
            while i < len(txt):
                s_ = txt[i].strip()
                i += 1
                if s_.startswith(")"):
                    break
                mc = _CPLX.match(s_)
                if mc:
                    block.append(complex(_tofloat(mc.group(1)), _tofloat(mc.group(2))))
                else:
                    mr = _REAL.match(s_)
                    if mr:
                        block.append(_tofloat(mr.group(1)))
            vals.append(block[-1] if block else np.nan)
            continue
        mc = _CPLX.match(rest)
        if mc:
            vals.append(complex(_tofloat(mc.group(1)), _tofloat(mc.group(2))))
        else:
            mr = _REAL.match(rest)
            vals.append(_tofloat(mr.group(1)) if mr else np.nan)
    if names:
        rows.append((names, vals))
    if not rows:
        return {}
    data = {}
    for j, k in enumerate(rows[0][0]):
        data[k] = np.array([v[j] if j < len(v) else np.nan for _, v in rows])
    out = {"header": header, "data": data, "n": len(rows)}
    head = header.get("analysis type", "").lower()
    sweep = rows[0][0][0]
    for cand in ("freq", "time", "dc"):
        if cand in data and data[cand].dtype.kind == "f":
            sweep = cand
            break
    out["sweep"] = sweep
    out["kind"] = head
    return out


def parse_opinfo(path: str) -> dict:
    """dcOpInfo（.info）→ {器件: {参数: 值}}。

    TYPE 段按器件类型分组列出参数名（"mos1" STRUCT( … )），VALUE 段按同样的顺序给出数值：

        "M7" "mos1" (
        3.175776e-04
        ...
        ) PROP(
        "model" "mos1"
        )

    只取最外层的数值；嵌套块（噪声分解之类）和 PROP 属性块跳过。
    """
    try:
        txt = open(path, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        return {}
    if "VALUE" not in txt:
        return {}
    iv = txt.index("VALUE")
    types, cur, depth = {}, None, 0
    for ln in txt[:iv]:
        s_ = ln.strip()
        m = _LINE.match(ln)
        if m and s_.endswith("STRUCT("):
            cur, depth = m.group(1), 1
            types[cur] = []
        elif cur is not None:
            if depth == 1 and m and "FLOAT" in s_:       # 每个参数一行，后面跟着自己的 PROP( … )
                types[cur].append(m.group(1))
            depth += s_.count("(") - s_.count(")")
            if depth <= 0:
                cur = None
    hdr = re.compile(r'^"([^"]+)"\s+"([^"]+)"\s*\($')
    res = {}
    dev = dtype = None
    vals = []
    depth = pd = 0                      # depth：数值块的嵌套深度；pd：PROP 属性块的嵌套深度
    in_prop = False
    for ln in txt[iv + 1:]:
        if ln.startswith("END"):
            break
        s_ = ln.strip()
        if dev is None:
            m = hdr.match(s_)
            if m:
                dev, dtype, vals, depth = m.group(1), m.group(2), [], 1
            continue
        if in_prop:
            pd += s_.count("(") - s_.count(")")
            if pd <= 0:
                dev = None
                in_prop = False
            continue
        if s_.startswith(")"):                          # 数值块或嵌套块结束
            depth -= 1
            if depth == 0:
                keys = types.get(dtype, [])
                res[dev] = {keys[k]: v for k, v in enumerate(vals) if k < len(keys)}
                if "PROP(" in s_:
                    in_prop, pd = True, 1
                else:
                    dev = None
            continue
        if s_.endswith("("):                            # 嵌套块开始，里面的内容不取
            depth += 1
            continue
        if depth == 1:
            try:
                vals.append(float(s_))
            except ValueError:
                pass
    return res


# ---------------------------------------------------------------- 在虚拟机里运行
def run(text: str, *, tag: str = "cmoslab", vm=None, host_dir: str | None = None, extra: str = "", info: dict | None = None) -> SpectreResult:
    """把 Spectre 网表放进虚拟机运行（普通账号，目录 guest_dir），取回 raw 目录并解析。

    ``extra`` 是运行前额外执行的 shell；``info`` 是 :func:`export` 返回的说明字典，挂在结果的 ``info`` 上（对照时要用）。
    """
    from . import vmware as VM
    vm = vm or VM.Vmware()
    vm.ensure_running()
    tag = re.sub(r"[^A-Za-z0-9_]", "_", tag) or "cmoslab"
    res = SpectreResult(netlist=text, tag=tag)
    res.info.update({k: v for k, v in (info or {}).items() if k not in ("dc", "dc_closed")})
    t0 = time.time()
    vm.shell(f'mkdir -p "{vm.guest_dir}" && rm -rf "{vm.guest_dir}/{tag}.scs" "{vm.guest_dir}/out/{tag}.raw"\ntrue\n')
    vm.push_text(f"{tag}.scs", text)
    body = (f'{extra}\n' if extra else "") + \
        f'mkdir -p out/{tag}.raw\n' + \
        f'spectre {tag}.scs -format psfascii -raw out/{tag}.raw > out/{tag}.raw/spectre.log 2>&1\n' + \
        'echo "SPECTRE_RC=$?"\n'
    rc, log = vm.shell(body)
    res.rc = rc
    m = re.search(r"SPECTRE_RC=(\d+)", log)
    spec_rc = int(m.group(1)) if m else rc
    raw_dir = host_dir or os.path.join(os.environ.get("CMOSLAB_OUT", os.path.join(os.getcwd(), "out")), "spectre", tag)
    try:
        vm.pull_dir(f"{vm.guest_dir}/out/{tag}.raw", raw_dir)
    except VM.VmError as ex:
        res.errors.append(f"取回结果失败：{ex}")
    res.elapsed = time.time() - t0
    res.raw_dir = raw_dir
    if os.path.isdir(raw_dir):
        for fn in sorted(os.listdir(raw_dir)):
            p = os.path.join(raw_dir, fn)
            if os.path.isfile(p):
                res.files[fn] = p
    lp = res.files.get("spectre.log")
    if lp:
        res.log = open(lp, encoding="utf-8", errors="replace").read()
        res.errors, res.warnings = parse_log(res.log)
    res.ok = spec_rc == 0 and os.path.isdir(raw_dir)
    load_raw(res)
    if not res.ok and not res.errors:
        res.errors.append(f"Spectre 返回 {spec_rc}" + ("；" + res.log.strip().splitlines()[-1][:200] if res.log.strip() else ""))
    return res


def load_raw(res: SpectreResult) -> SpectreResult:
    """解析 raw 目录里的 PSF 文件，结果写回 ``res``。"""
    import tempfile
    for fn, p in res.files.items():
        low = fn.lower()
        try:
            if low.endswith(".info"):
                res.op.update(parse_opinfo(p))
            elif low.endswith(".dc"):
                ps = parse_psf(p)
                if ps:
                    res.dc.update({k: float(v[0]) for k, v in ps["data"].items()})
                    res.info["dc_sweep"] = ps.get("sweep")
            elif low.endswith(".ac"):
                ps = parse_psf(p)
                if ps:
                    res.ac = {"freq": ps["data"].get(ps["sweep"]), "nodes": {k: v for k, v in ps["data"].items()}, "sweep": ps["sweep"]}
            elif "margin" in low and low.endswith(".stb"):
                ps = parse_psf(p)
                if ps:
                    res.info["margin"] = {k: np.asarray(v) for k, v in ps["data"].items()}   # 相位/增益裕度
            elif low.endswith(".stb"):
                ps = parse_psf(p)
                if ps:
                    res.stb = {"freq": ps["data"].get(ps["sweep"]), "data": dict(ps["data"]), "sweep": ps["sweep"]}
            elif "noise" in low and not low.endswith(".log"):
                ps = parse_psf(p)
                if ps:
                    res.noise = {"freq": ps["data"].get(ps["sweep"]), "data": dict(ps["data"]), "sweep": ps["sweep"]}
            elif low.endswith(".tran"):
                ps = parse_psf(p)
                if ps:
                    res.tran = {"time": ps["data"].get(ps["sweep"]), "nodes": dict(ps["data"]), "sweep": ps["sweep"]}
        except Exception as ex:                                # noqa: BLE001
            res.errors.append(f"解析 {fn} 失败：{ex}")
    return res
