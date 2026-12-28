"""指标提取：把“直流 → 重新线性化 → 频域/时域/噪声/摆幅”串成一次分析。

这是“叠加原理 + 偏置决定小信号参数”的落点：每一次 :func:`analyze` 都先用当时的参数解直流，
再在该工作点上重算 gm、gds、gmb、电容，然后做全部小信号分析。参数一变，整条链重走一遍。

分析的量与网表里的名字（供 ``.goals`` 引用）::

    gain_db        开环直流增益（差分输入按 vid = v+ − v− 计）
    gbw_hz         |A(s)| = 1 的频率（单位增益带宽）
    pm_deg gm_db   环路增益 β·A(反相端) 的相位裕度、增益裕度
    f_ug_hz        环路增益穿越频率
    p1_hz p2_hz    开环最低的两个极点；z1_hz / z1_rhp 最低的零点及其是否在右半平面；z_rhp_hz 最低的右半平面零点
    rout_ohm       输出电阻；cin_pf 输入电容
    cmrr_db psrr_db 直流共模抑制比、电源抑制比
    power_uw idd_ua  电源功耗、电源电流
    margin_min_mv  全部管子中最小的饱和余量（< 0 表示有线性的）
    vov_max_mv vov_min_mv  导通管子过驱动电压的上下限
    swing_v        输出摆幅（所有原本饱和的管子仍饱和的范围），vout_lo_v / vout_hi_v
    icmr_lo_v icmr_hi_v  输入共模范围
    sr_v_us        压摆率估计（尾电流 / 密勒电容或负载电容）
    area_um2       MOS 沟道面积之和 W·L
    en_1k_nv en_floor_nv flicker_hz noise_rms_uv   输入等效噪声
    cl_gain_db cl_bw_hz cl_peaking_db cl_zeta cl_rise_ns cl_overshoot_pct cl_settle_ns cl_stable
                   闭环指标
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import ac as AC
from . import dc as DC
from . import mna as M
from . import mosfet as MF
from . import netlist as N
from . import process as P
from . import topology as TOPO
from .netlist import GROUND
from .units import db, eng, num

TWO_PI = 2.0 * math.pi


# ---------------------------------------------------------------- 数据结构
@dataclass
class Analysis:
    """一次分析的全部结果。``metrics`` 是扁平数值表，``curves`` 给面板画图用。"""
    values: dict
    ok: bool = False
    message: str = ""
    dc: object = None
    nodes: dict = field(default_factory=dict)
    devices: list = field(default_factory=list)
    power: dict = field(default_factory=dict)
    # 有负反馈时主工作点是闭环工作点；下面三个是反相端由偏置源固定时的开环对照
    dc_open: object = None
    nodes_open: dict = field(default_factory=dict)
    devices_open: list = field(default_factory=list)
    power_open: dict = field(default_factory=dict)
    metrics: dict = field(default_factory=dict)
    curves: dict = field(default_factory=dict)
    poles: list = field(default_factory=list)
    zeros: list = field(default_factory=list)
    loop: dict = field(default_factory=dict)
    closed: dict = field(default_factory=dict)
    swing: dict = field(default_factory=dict)
    bias_windows: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    goals: dict = field(default_factory=dict)
    residual: float = float("inf")
    topo: dict = field(default_factory=dict)
    setup: dict = field(default_factory=dict)       # 输入/输出/反馈的认定

    def get(self, name, default=None):
        v = self.metrics.get(name)
        return default if v is None else v

    # ---------------------------------------------------------------- 导出
    def to_dict(self, curves=True) -> dict:
        d = {
            "ok": self.ok, "message": self.message, "values": dict(self.values),
            "nodes": dict(self.nodes), "devices": [dict(x) for x in self.devices],
            "power": dict(self.power), "metrics": dict(self.metrics),
            "poles": [dict(p) for p in self.poles], "zeros": [dict(z) for z in self.zeros],
            "loop": _complex(self.loop), "closed": _complex(self.closed), "swing": dict(self.swing),
            "bias_windows": {k: dict(v) for k, v in self.bias_windows.items()},
            "warnings": list(self.warnings), "goals": {k: dict(v) for k, v in self.goals.items()},
            "residual": self.residual if math.isfinite(self.residual) else None,
            "topology": _jsonable(self.topo), "setup": dict(self.setup),
        }
        if self.nodes_open:
            d["open"] = {"nodes": dict(self.nodes_open), "devices": [dict(x) for x in self.devices_open],
                         "power": dict(self.power_open)}
        if curves:
            d["curves"] = {k: {kk: (np.asarray(vv).tolist() if isinstance(vv, np.ndarray) else vv)
                               for kk, vv in v.items()} for k, v in self.curves.items()}
        return _jsonable(d)

    def summary(self) -> str:
        """给人工智能读的文字摘要。数字全部来自这次分析，不凭印象补。"""
        if not self.ok:
            s = f"【{self.setup.get('title', '')}】直流不收敛：{self.message or '未知原因'}"
            if self.nodes:
                s += "\n  节点电压：" + "，".join(f"{k}={v:.3f}" for k, v in self.nodes.items())
            return s
        m = self.metrics
        co = self.setup.get("closed_op")
        it = co["iterations"] if co and co.get("iterations") else self.dc.iterations
        L = [f"【{self.setup.get('title', '')}】直流收敛（{it} 次迭代{'+反馈延拓' if co else ''}，{self.dc.method}），"
             f"功耗 {eng(m.get('power_uw', 0) * 1e-6, 'W')}，电源电流 {eng(m.get('idd_ua', 0) * 1e-6, 'A')}"]
        if "gain_db" in m:
            L.append(f"  开环：增益 {m['gain_db']:.2f} dB，GBW {eng(m.get('gbw_hz', 0), 'Hz')}，"
                     f"p1 {eng(m.get('p1_hz', 0), 'Hz')}" + (f"，p2 {eng(m['p2_hz'], 'Hz')}" if m.get("p2_hz") else "")
                     + (f"，零点 {eng(m['z1_hz'], 'Hz')}（{'右半平面' if m.get('z1_rhp') else '左半平面'}）" if m.get("z1_hz") else "")
                     + f"；Rout {eng(m.get('rout_ohm'), 'Ω')}，Cin {eng((m.get('cin_pf') or 0) * 1e-12, 'F')}")
        if self.loop.get("pm_deg") is not None:
            L.append(f"  环路（β={self.setup.get('beta', 1):g}）：穿越 {eng(self.loop['f_ug_hz'], 'Hz')}，"
                     f"PM {self.loop['pm_deg']:.1f}°，GM {('%.1f dB' % self.loop['gm_db']) if self.loop.get('gm_db') is not None else '∞'}，"
                     f"低频环路增益 {self.loop['t_dc_db']:.1f} dB")
        elif self.loop.get("skip"):
            L.append(f"  环路：{self.loop['skip']}")
        co = self.setup.get("closed_op")
        if co:
            L.append(f"  闭环工作点（β={co.get('beta', 1):g}，参考 E={co.get('ref', 0):.3f} V）：输出 {co['vout']:.4f} V"
                     f"（理想 {_opt(co.get('ideal'), '{:.4f}', '?')} V，反相端固定偏置时 {co['vout_open']:.4f} V）；"
                     f"功耗 {eng(self.power_open.get('total_w', 0), 'W')} → {eng(m.get('power_uw', 0) * 1e-6, 'W')}，"
                     f"小信号量都在这个工作点上线性化")
        if self.closed:
            c = self.closed
            if c.get("stable"):
                L.append(f"  闭环：稳定，DC {c.get('gain_db', 0):.3f} dB，−3 dB {eng(c.get('bw_hz'), 'Hz')}，"
                         f"峰化 {_opt(c.get('peaking_db'), '{:.2f} dB')}，"
                         f"{_opt(c.get('zeta'), 'ζ={:.3f}', '单实极点')}，"
                         f"上升 {_opt(c.get('rise_ns'), '{:.2f} ns')}，过冲 {_opt(c.get('overshoot_pct'), '{:.1f}%')}，"
                         f"建立(2%) {_opt(c.get('settle_ns'), '{:.2f} ns')}")
            else:
                L.append(f"  闭环：{'不稳定' if c.get('stable') is False else '无法判定'}"
                         + (f"，右半平面极点 {', '.join(eng(p, 'Hz') for p in c['rh_poles_hz'])}" if c.get("rh_poles_hz") else ""))
        if self.swing:
            s = self.swing
            if s.get("vout_hi_v") is not None:
                L.append(f"  摆幅：输出 {s['vout_lo_v']:.3f} – {s['vout_hi_v']:.3f} V（{s['swing_v']:.3f} Vpp；"
                         f"上限受限于 {s.get('limit_hi', '?')}，下限受限于 {s.get('limit_lo', '?')}）")
            if s.get("icmr_lo_v") is not None:
                L.append(f"  输入共模范围：{s['icmr_lo_v']:.3f} – {s['icmr_hi_v']:.3f} V"
                         f"（下限：{s.get('icmr_lo_v_why') or '超出扫描范围'}；上限：{s.get('icmr_hi_v_why') or '超出扫描范围'}）")
        if "en_floor_nv" in m:
            L.append(f"  噪声：@1 kHz {m['en_1k_nv']:.1f} nV/√Hz，热噪声底 {m['en_floor_nv']:.1f} nV/√Hz，"
                     f"闪烁拐点 {eng(m.get('flicker_hz'), 'Hz')}，输出 RMS {eng((m.get('noise_rms_uv') or 0) * 1e-6, 'V')}"
                     f"（{'闭环' if m.get('noise_closed') else '开环'}，10 Hz – {eng(m.get('noise_fmax_hz'), 'Hz')}）")
        bad = [x for x in self.devices if x["region"] == "triode" or (x["region"] != "cutoff" and x["sat_margin_mv"] < 0)]
        if bad:
            L.append("  ⚠ 未饱和：" + "，".join(f"{x['name']}(余量 {x['sat_margin_mv']:.0f} mV)" for x in bad))
        if self.warnings:
            L.append("  ⚠ " + "；".join(self.warnings))
        if self.goals:
            parts = []
            for k, g in self.goals.items():
                parts.append(f"{k} {_fmt(k, g['value'])} {goal_text(k, g)} {'✓' if g['ok'] else '✗'}")
            L.append("  目标：" + "；".join(parts) + f"　→ 残差 {self.residual:.3g}")
        return "\n".join(L)

    def table(self) -> str:
        """器件工作点表（文字）。"""
        head = f"  {'器件':<6}{'类型':<6}{'区域':<4}{'Vgs':>7}{'Vds':>7}{'Vov':>7}{'Id':>10}{'gm':>10}{'gds':>10}{'ro':>9}{'余量mV':>8}{'Cgs':>8}{'Cgd':>7}"
        rows = [head]
        for x in self.devices:
            rows.append(f"  {x['name']:<6}{x['type']:<6}{x['region_cn']:<4}{x['vgs']:>7.3f}{x['vds']:>7.3f}{x['vov']:>7.3f}{eng(x['id'], 'A'):>10}"
                       f"{eng(x['gm'], 'S'):>10}{eng(x['gds'], 'S'):>10}{eng(x['ro'], 'Ω'):>9}{x['sat_margin_mv']:>8.0f}"
                       f"{x['cgs'] * 1e15:>8.1f}{x['cgd'] * 1e15:>7.1f}")
        return "\n".join(rows)


def _complex(d: dict) -> dict:
    """把复数写成 [实部, 虚部]，其余照抄。"""
    return {k: ([float(v.real), float(v.imag)] if isinstance(v, complex) else v) for k, v in d.items()}


def _jsonable(o):
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, (np.bool_,)):
        return bool(o)
    return o


_PREFIXES = {"": (1.0, ""), "k": (1e3, "k"), "meg": (1e6, "M"), "g": (1e9, "G"), "m": (1e-3, "m"), "u": (1e-6, "µ"),
            "n": (1e-9, "n"), "p": (1e-12, "p"), "f": (1e-15, "f")}
_UNITS = {"hz": "Hz", "ohm": "Ω", "v": "V", "a": "A", "w": "W", "s": "s", "f": "F", "m2": "m²", "db": "dB", "deg": "°", "pct": "%", "vus": "V/µs"}


def split_metric(name: str):
    """把指标名拆成 (词干, 倍率, 单位)：``gbw_mhz`` → ('gbw', 1e6, 'Hz')，``gain_db`` → ('gain', 1, 'dB')。

    认不出单位后缀返回 None。这样目标里可以写 ``power_mw <= 2``、``gbw_mhz >= 10``，由 :func:`metric_in` 换算。
    """
    n = name.lower()
    if n.endswith("_v_us"):
        return n[:-5], 1.0, "vus"
    if "_" not in n:
        return None
    stem, suf = n.rsplit("_", 1)
    # SPICE bare "m" remains milli. Frequency suffixes in goal names
    # follow the documented MHz convention. Use megHz or Hz for clarity.
    if suf == "mhz":
        return stem, 1e6, "hz"
    if suf in _UNITS:
        return stem, 1.0, suf
    for u in ("ohm", "hz", "m2", "db", "v", "a", "w", "s", "f"):
        if suf.endswith(u) and suf[:-len(u)] in _PREFIXES and len(suf) > len(u):
            return stem, _PREFIXES[suf[:-len(u)]][0], u
    return None


def metric_in(metrics: dict, name: str):
    """按名字取指标值；单位后缀不同时换算成所写单位（``power_mw`` 取 ``power_uw`` 除以 1000）。没有返回 None。"""
    name = name.lower()
    if name in metrics:
        v = metrics[name]
    else:
        sp = split_metric(name)
        if sp is None:
            return None
        v = None
        for k, val in metrics.items():
            sk = split_metric(k)
            if sk and sk[0] == sp[0] and sk[2] == sp[2] and val is not None:
                v = val * sk[1] / sp[1]
                break
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def _opt(v, fmt: str, none: str = "—") -> str:
    """有值就格式化，None/nan 显示为 ``none``。"""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return none
    return fmt.format(v)


def _fmt(name: str, v) -> str:
    """按指标名的单位后缀格式化：``_fmt('power_uw', 668)`` → '668 µW'，``_fmt('gain_db', 32.1)`` → '32.10 dB'。"""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "—"
    sp = split_metric(name)
    if sp is None:
        return num(v)
    stem, scale, unit = sp
    if unit in ("db", "deg", "pct"):
        return f"{v:.2f} {_UNITS[unit]}"
    return eng(v * scale, _UNITS[unit])


# ---------------------------------------------------------------- 认定输入、输出、反馈
def _out_spec(circ):
    outs = [o.lower() for o in circ.outs if o.lower() != GROUND]
    if not outs:                                            # 网表没写 .out：按常用名猜，再不行取“只被驱动、不驱动别人”的节点
        a, b = circ.output_pair()
        outs = [x.lower() for x in (a, b) if x.lower() != GROUND]
    if len(outs) >= 2:
        return [(outs[0], 1.0), (outs[1], -1.0)], outs, True
    return [(outs[0], 1.0)], outs, False


def _supply_source(circ):
    for node in circ.supply:
        for e in circ.elems:
            if e.kind == "V" and node in (e.nodes[0].lower(), e.nodes[1].lower()):
                return e.name
    vs = [e for e in circ.elems if e.kind == "V"]
    return max(vs, key=lambda e: abs(e.dc)).name if vs else None


def _first_cross(f, y, level=1.0):
    """|y| 首次下穿 level 的频率（对数插值）。"""
    ly = np.log10(np.maximum(np.abs(y), 1e-300))
    lt = math.log10(level)
    for i in range(len(f) - 1):
        if ly[i] >= lt >= ly[i + 1] and ly[i] != ly[i + 1]:
            w = (ly[i] - lt) / (ly[i] - ly[i + 1])
            return 10 ** (math.log10(f[i]) + w * (math.log10(f[i + 1]) - math.log10(f[i])))
    return None


def _first_below(f, y, level):
    for i in range(len(f) - 1):
        if y[i] >= level >= y[i + 1] and y[i] != y[i + 1]:
            w = (y[i] - level) / (y[i] - y[i + 1])
            return 10 ** (math.log10(f[i]) + w * (math.log10(f[i + 1]) - math.log10(f[i])))
    return None


# ---------------------------------------------------------------- 噪声源表
def noise_sources(circ, ops, process):
    src = []
    temp = float(circ.options.get("temp", process.temp_c))
    for m, o in zip(circ.moses, ops):
        src.append((m.d, m.s, o.sn_th, o.sn_fl, process.model(m.type).at(m.l).af))
    for e in circ.elems:
        if e.kind == "R" and e.value > 0:
            src.append((e.nodes[0], e.nodes[1], AC.resistor_psd(e.value, temp), 0.0, 1.0))
    return src


# ---------------------------------------------------------------- 摆幅与共模范围
def device_status(ref: dict, devices: list, margin: float = 0.0, id_frac: float = 0.1) -> tuple:
    """与参考工作点比：``ref`` = {器件名: 参考电流}（小写名），原本导通的管子必须仍导通且饱和。

    只看“当前还导通”的管子会被假平台骗过：偏置把两只管子都关掉时，谁都不算数，余量反而最大。
    截止按模型自己的判据（过驱动电压 ≤ 0）算，不按电流比例：电流本身常常就是设计变量。
    返回 (第一处不合要求的原因, 参考管子里的最小饱和余量 V；截止记 −1)。"""
    worst, why = math.inf, ""
    for d in devices:
        if d["name"].lower() not in ref:
            continue
        m = -1.0 if d["region"] == "cutoff" else d["sat_margin_mv"] * 1e-3
        if m < worst:
            worst = m
        if why == "" and (m < margin):
            why = f"{d['name']} 截止" if m == -1.0 else f"{d['name']} 退出饱和"
    return why, worst


def _closed_point(circ, process, d, inv_src, noninv_src, beta, out_nodes, res, fast: bool):
    """解闭环的非线性工作点。成功返回原电路在该工作点的直流解，失败返回 None（调用方退回开环工作点）。

    有同相端时让闭环输出跟随同相端的直流电压（E = 0，跟随器/同相放大）；只有反相输入时让输出停在
    开环时的值。解出来后和开环工作点对照：原本正常的管子在闭环下掉了、或输出明显偏离理想值，都记成警告——
    这正是“偏置变了，小信号也跟着变”的信号，不是错误。
    """
    v_ni = None
    if noninv_src:
        node = next((n.lower() for n in circ.elem(noninv_src).nodes if n.lower() != GROUND), None)
        v_ni = d.v(node) if node else None
    kw = {"noninv_v": v_ni} if v_ni is not None else {"out_ideal": d.v(out_nodes[0])}
    try:
        dcl = DC.close_loop(circ, process, inv_src, beta, out_nodes, steps=4 if fast else 8, x_open=d.x, **kw)
    except Exception as ex:                                  # noqa: BLE001
        res.warnings.append(f"闭环工作点求不出来（{type(ex).__name__}: {ex}），小信号按开环工作点线性化")
        return None
    if not dcl.converged:
        res.warnings.append(f"{dcl.message or '闭环直流不收敛'}；小信号按开环工作点线性化")
        return None
    info = dict(getattr(dcl, "closed_loop", {}))
    vout = dcl.v(out_nodes[0])
    info.update(vout=vout, vout_open=d.v(out_nodes[0]))
    res.setup["closed_op"] = info
    lost = _lost(dcl.ops, _keep_set(d.ops), 0.0)
    if lost:
        res.warnings.append(f"闭环工作点下{lost}（开环偏置时正常）")
    if info.get("ideal") is not None and abs(vout - info["ideal"]) > 0.02:
        res.warnings.append(f"闭环输出 {vout:.3f} V 偏离理想值 {info['ideal']:.3f} V（环路增益不够，或输出超出了摆幅）")
    return dcl


def _keep_set(ops, id_min=1e-9):
    """原本饱和且导通的管子：摆幅、共模范围都以它们保持正常工作为准。"""
    return {o.name.lower(): o for o in ops if o.region == "saturation" and o.id > id_min}


def _lost(ops, keep: dict, margin=0.0, id_frac=0.1):
    """第一只不再正常工作的参考管子及原因（截止 / 退出饱和）；都正常返回 None。"""
    for o in ops:
        ref = keep.get(o.name.lower())
        if ref is None:
            continue
        if o.region == "cutoff" or o.id < id_frac * ref.id:
            return f"{o.name} 截止"
        if o.sat_margin < margin:
            return f"{o.name} 退出饱和"
    return None


def _off_rail(circ, x, sys_) -> bool:
    """有节点被拉出电源范围。模型里没有衬底结二极管，理想电流源能把节点拽到轨外，要人工拦住。"""
    vmax = max([abs(e.dc) for e in circ.elems if e.kind == "V"] + [0.0]) + 0.05
    return any(v < -0.05 or v > vmax for v in x[:circ.n])


def output_swing(circ, process, d, node, step_v=0.01, span_v=3.0, margin=0.0):
    """强制输出节点电压向上/向下扫，直到原本饱和的管子截止、退出饱和，或直流无解。"""
    if d.sys is None:
        return {}
    keep = _keep_set(d.ops)
    nb = circ.n + len(d.sys.branch)
    v0 = d.v(node)
    res = {"node": node, "nominal_v": v0, "vout_hi_v": None, "vout_lo_v": None, "limit_hi": "", "limit_lo": ""}
    for direction, key, lkey in ((1.0, "vout_hi_v", "limit_hi"), (-1.0, "vout_lo_v", "limit_lo")):
        sysf = DC.DCSystem(circ, process, force={node: v0}, cmfb=False)
        x = np.zeros(sysf.N)
        x[:nb] = d.x[:nb]
        last_good, why, k = None, f"扫到 {v0 + direction * span_v:.2f} V 仍满足", 0
        while k * step_v < span_v:
            k += 1
            v = v0 + direction * k * step_v
            sysf.force[node] = v
            xn, ok, _, _ = sysf.newton(x, DC.GMIN_FINAL, 1.0, d.overrides)
            if not ok:
                xn, ok, _, _, _ = sysf.solve(x, d.overrides)
            if not ok:
                why = "直流无解（电流源枯竭）"
                break
            if _off_rail(circ, xn, sysf):
                why = "节点电压被拉出电源范围（理想电流源 / 衬底结）"
                break
            why = _lost(DC.operating_points(sysf, xn), keep, margin)
            if why:
                break
            x, last_good = xn, v
        res[key] = v0 if last_good is None else last_good
        res[lkey] = why
    if res["vout_hi_v"] is not None and res["vout_lo_v"] is not None:
        res["swing_v"] = res["vout_hi_v"] - res["vout_lo_v"]
    return res


def input_cm_range(circ, process, d, in_sources, step_v=0.01, span_v=2.0, margin=0.0):
    """Certify the contiguous, all-on/all-saturated interval around a valid bias.

    A unity follower varies its actual free input; otherwise both voltage
    sources shift together. A pre-existing triode/cutoff device must never be
    silently omitted from the common-mode performance interval.
    """
    if len(in_sources) < 2 or d.sys is None:
        return {}
    mode = "equal_input_shift"
    if len(in_sources)==2 and getattr(d,"follower",None) is not None:
        free = [n for n in in_sources if n.lower() not in d.overrides]
        if len(free)==1:
            d = d.follower
            circ, in_sources = d.circ, free
            mode = "unity_follower"
    base = {s.lower(): float(d.overrides.get(s.lower(), circ.elem(s).dc)) for s in in_sources}
    nominal = sum(base.values()) / len(base)
    res = {"icmr_mode": mode, "icmr_nominal_v": nominal, "icmr_step_v": step_v,
           "icmr_lo_v": None, "icmr_hi_v": None}
    # Preserve output_swing's deliberately different "previously on" scope,
    # but an amplifier's ICMR requires every intended device at the anchor.
    bad = next((o for o in d.ops if o.region != "saturation" or o.id <= 1e-9
                or o.sat_margin < margin), None)
    if not d.ops or bad is not None or _off_rail(circ, d.x, d.sys):
        why = ("标称工作点不满足："+bad.name+" "+bad.region if bad is not None
               else "标称工作点没有有效的全部饱和器件或节点超轨")
        res.update(icmr_lo_v_why=why, icmr_hi_v_why=why, icmr_valid=False)
        return res
    keep = _keep_set(d.ops)
    sys_ = DC.DCSystem(circ, process, cmfb=False)
    nb = circ.n + len(sys_.branch)
    res["icmr_valid"] = True
    for direction, key in ((1.0, "icmr_hi_v"), (-1.0, "icmr_lo_v")):
        x = np.zeros(sys_.N)
        x[:nb] = d.x[:nb]
        # The anchor itself is a verified point, even if the first step fails.
        last_good, why, k = 0.0, "", 0
        while k * step_v < span_v:
            k += 1
            dv = direction * k * step_v
            ov = dict(d.overrides)
            for s_, b in base.items():
                ov[s_] = b + dv
            xn, ok, _, _ = sys_.newton(x, DC.GMIN_FINAL, 1.0, ov)
            if not ok:
                why = "直流无解"
                break
            if _off_rail(circ, xn, sys_):
                why = "节点电压被拉出电源范围（理想电流源 / 衬底结）"
                break
            why = _lost(DC.operating_points(sys_, xn), keep, margin)
            if not why:
                vmax = max([abs(e.dc) for e in circ.elems if e.kind == "V"] + [0.0])
                vcm = nominal + dv
                if vcm > vmax + 1e-9 or vcm < -1e-9:
                    why = "输入共模超出电源范围"
                    break
            if why:
                break
            x, last_good = xn, dv
        res[key] = nominal + last_good
        res[key + "_why"] = why or "达到扫描边界"
    return res


# ---------------------------------------------------------------- 主入口
def analyze(nl: N.Netlist, values=None, process=None, *, feedback=None, closed=True, step=None, noise=None, swing=None,
            curves=True, fast=False, bias_windows=False, title=None) -> Analysis:
    """完整分析一组参数。``fast=True`` 只算优化器需要的核心指标：``step`` / ``noise`` / ``swing`` 不给时都不做
    （频率点也取稀一些）；显式给 True 的照样做，所以优化目标里可以放阶跃、噪声、摆幅类的指标。"""
    step_ = (not fast) if step is None else bool(step)
    noise_ = (not fast) if noise is None else bool(noise)
    swing_ = (not fast) if swing is None else bool(swing)
    process = nl.resolve_process(process)
    values = {k: float(v) for k, v in {**nl.params, **(values or {})}.items()}
    res = Analysis(values=dict(values))
    res.setup["title"] = title or nl.title
    try:
        circ = nl.resolve(values, process)
    except Exception as ex:                                  # 参数超出表达式定义域等
        res.message = f"网表无法求值：{ex}"
        res.metrics.update(residual_hard=1e3)
        return res
    res.dc = d = DC.solve_dc(circ, process)
    res.setup.update(inputs=[circ.elem(s).name for s in circ.inps], supply=_supply_source(circ),
                     inputs_auto=bool(getattr(circ, "inps_auto", False)))
    if not d.converged:
        res.message = d.message or "直流不收敛"
        res.nodes = {n: d.v(n) for n in circ.nodes}
        res.metrics.update(residual_hard=1e3)
        res.goals, res.residual = _goals({}, circ.goals, res)
        return res
    res.ok = True
    if d.message:
        res.warnings.append(d.message)
    m = res.metrics
    sup = res.setup["supply"]

    def _report_dc(d_, open_: bool = False) -> None:
        """把一个直流工作点写进结果。``open_=True`` 只存成开环对照（反相端由偏置源固定时的工作点）。"""
        nodes = {n: float(d_.v(n)) for n in circ.nodes}
        devices = [_dev(mo, o) for mo, o in zip(circ.moses, d_.ops)]
        power = {"total_w": float(d_.power["total"]), "sources": {k: dict(v) for k, v in d_.power["sources"].items()}}
        if open_:
            res.dc_open, res.nodes_open, res.devices_open, res.power_open = d_, nodes, devices, power
            return
        res.dc, res.nodes, res.devices, res.power = d_, nodes, devices, power
        m["power_uw"] = power["total_w"] * 1e6
        if sup and sup in d_.power["sources"]:
            m["idd_ua"] = abs(float(d_.power["sources"][sup]["current_out"])) * 1e6
        sat = [o for o in d_.ops if o.id > 1e-9]
        m["margin_min_mv"] = min(o.sat_margin for o in d_.ops) * 1e3 if d_.ops else None
        m["vov_max_mv"] = max(o.vov for o in sat) * 1e3 if sat else None
        m["vov_min_mv"] = min(o.vov for o in sat) * 1e3 if sat else None
        m["area_um2"] = sum(mo.w * mo.l * max(mo.nf, 1.0) * mo.m for mo in circ.moses) * 1e12   # 总宽 = W·nf·m
        warn_vov = float(circ.options.get("warn_vov", 0.08))
        weak = [o.name for o in sat if o.vov < warn_vov]
        if weak:
            res.warnings.append(f"过驱动电压偏小（< {warn_vov * 1e3:.0f} mV，失配与速度敏感）：{', '.join(weak)}")

    _report_dc(d, True)

    # ---------------- 小信号：在工作点上重新线性化
    OUT, out_nodes, diff_out = _out_spec(circ)
    res.setup.update(output=out_nodes, differential_output=diff_out)
    ins = [circ.elem(s).name for s in circ.inps]
    L = M.Mna(circ).stamp(d.ops)
    Hd = AC.at_dc(L, ins, [OUT])[0] if ins else np.zeros(0)
    if len(ins) >= 2:
        k = int(np.argmax(Hd.real))                          # 同相端 = 直流增益为正的那个
        ni, iv = k, 1 - k
        inv_src, noninv_src = ins[iv], ins[ni]
        adm = (Hd[ni] - Hd[iv]) / 2.0
        acm = (Hd[ni] + Hd[iv]) / 2.0
    elif len(ins) == 1:
        inv_src, noninv_src = (ins[0], None) if Hd[0].real < 0 else (None, ins[0])
        adm, acm = Hd[0], 0.0
    else:
        inv_src = noninv_src = None
        adm = acm = 0.0
        res.warnings.append("没有找到输入源：在网表里写 .in <电压源名>，或给输入电压源加 AC=1（只算了直流）")
    res.setup.update(inverting=inv_src, noninverting=noninv_src)

    beta = float(feedback.get("beta", circ.beta)) if feedback else float(circ.beta)
    res.setup["beta"] = beta
    dcl = _closed_point(circ, process, d, inv_src, noninv_src, beta, out_nodes, res, fast) \
        if (inv_src and (closed or feedback) and beta > 0) else None
    if dcl is not None:
        d = dcl                                  # 主工作点 = 闭环工作点：下面的小信号量都在它上面线性化
        L = M.Mna(circ).stamp(d.ops)
        Hd = AC.at_dc(L, ins, [OUT])[0]
        adm, acm = ((Hd[ni] - Hd[iv]) / 2.0, (Hd[ni] + Hd[iv]) / 2.0) if len(ins) >= 2 else (Hd[0], 0.0)
    _report_dc(d)

    def gain_curve(freqs):
        if not ins:
            return np.zeros(len(freqs), dtype=complex)
        H = AC.transfer(L, freqs, ins, [OUT])[:, :, 0]
        if len(ins) >= 2:
            return (H[:, ni] - H[:, iv]) / 2.0
        return H[:, 0]

    poles = AC.poles(L)
    res.poles = [_pz(p) for p in poles]
    m["gain_db"] = db(abs(adm)) if adm != 0 else -300.0
    if poles.size:
        m["p1_hz"] = abs(poles[0]) / TWO_PI
        m["p2_hz"] = abs(poles[1]) / TWO_PI if poles.size > 1 else None
    if noninv_src or inv_src:
        src0 = noninv_src or inv_src
        z = AC.zeros(L, src0, OUT)
        res.zeros = [_pz(zz) for zz in z]
        rhp = [abs(zz) / TWO_PI for zz in z if zz.real > 0]
        m["z_rhp_hz"] = min(rhp) if rhp else None
        if z.size:
            m["z1_hz"] = abs(z[0]) / TWO_PI                    # 最低的零点：米勒运放里就是补偿零点
            m["z1_rhp"] = 1.0 if z[0].real > 0 else 0.0

    # 频率轴：从主极点以下两个十倍程到最高极点的 30 倍
    f_lo = max(1.0, (m.get("p1_hz") or 1e3) / 100.0)
    f_hi = min(1e12, max(1e6, 30.0 * (abs(poles[-1]) / TWO_PI if poles.size else 1e6), 1e4 * (m.get("p1_hz") or 1e3)))
    f = AC.logspace(f_lo, f_hi, max(60, int((24 if fast else 48) * math.log10(f_hi / f_lo))))
    A = gain_curve(f)
    gbw = _first_cross(f, A)
    m["ac_gain_db"] = db(float(np.max(np.abs(A)))) if A.size else None   # 中频（交流）增益：交流耦合电路的 DC 增益无意义
    m["gbw_hz"] = gbw if gbw else (abs(adm) * m["p1_hz"] if adm and m.get("p1_hz") else None)
    m["fug_hz"] = m["gbw_hz"]
    m["unity_cross_hz"] = gbw  # no extrapolated value for pass/fail tests
    m["open_bw_hz"] = _first_cross(f, A, abs(adm)/math.sqrt(2)) if abs(adm) > 1e-12 else None
    m["a0_db"] = m["gain_db"]

    # ---------------- 端口
    try:                                                      # 输入源置零（栅极交流地）时量 Rout
        rz = AC.port_impedance(L, [out_nodes[0]], [1e3])
        m["rout_ohm"] = float(np.real(rz[0])) if np.isfinite(rz[0]) else None
    except ValueError:
        m["rout_ohm"] = None
    if ins:
        node_in = next((n.lower() for n in circ.elem(ins[0]).nodes if n.lower() != GROUND), GROUND)
        if node_in != GROUND:                             # 只断开被测输入，其余输入仍是交流地
            Lz = M.Mna(circ, open_sources=[ins[0].lower()]).stamp(d.ops)
            yin = 1.0 / AC.port_impedance(Lz, [node_in], [1e6])[0]
            m["rin_ohm"] = float(1.0 / yin.real) if yin.real > 0 else None
            m["cin_pf"] = float(yin.imag / (TWO_PI * 1e6)) * 1e12 if yin.imag > 0 else 0.0
    m["cmrr_db"] = db(abs(adm / acm)) if acm != 0 and adm else (300.0 if adm else None)
    sup_src = sup
    if sup_src and ins:
        Hs = AC.at_dc(L, [sup_src], [OUT])[0, 0]
        m["psrr_db"] = db(abs(adm / Hs)) if Hs != 0 and adm else (300.0 if adm else None)

    # ---------------- 环路与闭环
    if inv_src and (closed or feedback):
        T_dc = beta * adm                                # 反相端的直流增益是 −adm，环路增益为正
        T = -beta * AC.transfer(L, f, [inv_src], [OUT])[:, 0, 0]
        pm = AC.phase_margin(f, T)
        if pm["f_ug"]:
            ff = AC.logspace(pm["f_ug"] / 10.0, pm["f_ug"] * 10.0, 240)   # 穿越点附近细扫，PM/GM 更准
            Tf = -beta * AC.transfer(L, ff, [inv_src], [OUT])[:, 0, 0]
            pm2 = AC.phase_margin(ff, Tf, ref_phase=0.0)
            pm = {**pm, **{k: v for k, v in pm2.items() if v is not None and k in ("f_ug", "pm_deg", "f_180", "gm_db")}}
        res.loop = {"f_ug_hz": pm["f_ug"], "pm_deg": pm["pm_deg"], "gm_db": pm["gm_db"], "f_180_hz": pm["f_180"],
                    "t_dc": complex(T_dc), "t_dc_db": db(abs(T_dc)), "positive": bool(T_dc.real < 0)}
        m["pm_deg"], m["gm_db"], m["f_ug_hz"] = pm["pm_deg"], pm["gm_db"], pm["f_ug"]
        m["t_dc_db"] = res.loop["t_dc_db"]
        drive = noninv_src or inv_src
        Lcl = M.Mna(circ).stamp(d.ops, feedback={"source": inv_src, "beta": beta, "out": OUT})
        pcl = AC.poles(Lcl)
        rh = [abs(p) / TWO_PI for p in pcl if p.real > 0]
        Hcl0 = AC.at_dc(Lcl, [drive], [OUT])[0, 0]
        stable = len(rh) == 0
        cl = {"stable": stable, "rh_poles_hz": rh, "gain_db": db(abs(Hcl0)) if Hcl0 != 0 else -300.0,
              "dc_gain": float(Hcl0.real), "poles": [_pz(p) for p in pcl]}
        if pcl.size:
            dom = pcl[0]
            cl["zeta"] = float(-dom.real / abs(dom)) if abs(dom.imag) > 1e-9 * abs(dom) else None
            cl["fn_hz"] = float(abs(dom.imag) / TWO_PI)
        m["cl_stable"] = 1.0 if stable else 0.0
        m["cl_gain_db"] = cl["gain_db"]
        m["cl_zeta"] = cl.get("zeta")
        Hcl = AC.transfer(Lcl, f, [drive], [OUT])[:, 0, 0]
        a0 = abs(Hcl[0])
        pk = float(np.abs(Hcl).max())
        cl["peaking_db"] = db(pk / a0) if a0 > 0 else None
        cl["bw_hz"] = _first_below(f, np.abs(Hcl), a0 / math.sqrt(2))
        m["cl_bw_hz"] = cl["bw_hz"]
        m["cl_peaking_db"] = cl["peaking_db"]
        if not stable:
            res.warnings.append(f"闭环不稳定：右半平面极点 {', '.join(eng(p, 'Hz') for p in rh)}")
        if res.loop.get("positive"):
            res.warnings.append("低频环路增益为负：反馈环里是正反馈（接到了同相端，或环内反相级数为偶数）")
        if step_:
            fug = pm["f_ug"] or (cl["fn_hz"] or 1e6)
            t_total = max(40.0 / fug, 20.0 / (abs(pcl[0]) / TWO_PI if pcl.size else fug))
            n = int(min(20000, max(3000, t_total * 400.0 * fug)))    # 步长 ≤ 1/(400·f_ug)：上升时间里要有几十个点
            t, y = AC.step_response(Lcl, [drive], [OUT], t_total, n)
            mt = AC.step_metrics(t, y[:, 0])
            cl.update(rise_ns=mt.get("rise_time") * 1e9 if mt.get("rise_time") else None,
                      overshoot_pct=mt.get("overshoot_pct"), settle_ns=mt.get("settle_time_2pct") * 1e9 if mt.get("settle_time_2pct") else None,
                      ring_hz=mt.get("ring_freq_hz"))
            m["cl_rise_ns"], m["cl_overshoot_pct"], m["cl_settle_ns"] = cl.get("rise_ns"), cl.get("overshoot_pct"), cl.get("settle_ns")
            if curves:
                res.curves["step"] = {"t": t, "y": y[:, 0]}
            res.curves.setdefault("cl", {})["f"] = f
            res.curves["cl"]["mag_db"] = db(np.abs(Hcl))
        res.closed = cl
        if curves:
            res.curves["loop"] = {"f": f, "mag_db": db(np.abs(T)), "phase": np.degrees(np.unwrap(np.angle(T)))}
    elif ins:
        res.loop = {"skip": "只有一个输入且增益为正（找不到反相端）：不构成负反馈，未算环路/闭环"}

    if curves:
        res.curves["bode"] = {"f": f, "mag_db": db(np.abs(A)), "phase": np.degrees(np.unwrap(np.angle(A)))}

    # ---------------- 噪声
    if noise_ and ins:
        srcs = noise_sources(circ, d.ops, process)
        fn = AC.logspace(10.0, max(1e6, 100.0 * (m["gbw_hz"] or 1e6)), 240)
        So = AC.noise_psd(L, fn, OUT, srcs)
        Hn = gain_curve(fn)
        en = np.sqrt(np.maximum(So, 0.0)) / np.maximum(np.abs(Hn), 1e-300)
        floor = float(np.min(en))                      # 热噪声底：带内最低点（闪烁已退、增益还没滚降）
        i1k = int(np.argmin(np.abs(fn - 1e3)))
        m["en_1k_nv"] = float(en[i1k]) * 1e9
        m["en_floor_nv"] = floor * 1e9
        fc = [ff for ff, e in zip(fn, en) if e <= floor * math.sqrt(2.0)]
        m["flicker_hz"] = fc[0] if fc else None
        m["noise_fmax_hz"] = float(fn[-1])
        if inv_src and (closed or feedback) and res.closed.get("stable"):
            # 闭环输出噪声：同一组噪声源直接注入闭环线性化电路（不是 开环/|1+T|² —— 那只对输入参考噪声成立，
            # 对环内深处（第一级输出、第二级）的噪声源是近似的）
            So_cl = AC.noise_psd(Lcl, fn, OUT, srcs)
            Hcl_n = AC.transfer(Lcl, fn, [drive], [OUT])[:, 0, 0]
            m["noise_rms_uv"] = AC.integrate_noise(fn, So_cl) * 1e6                 # 闭环输出噪声
            m["noise_closed"] = 1.0
            if curves:
                res.curves["cl_noise"] = {"f": fn, "so_nv2": np.sqrt(np.maximum(So_cl, 0.0)) * 1e9,
                                          "en_nv": np.sqrt(np.maximum(So_cl, 0.0)) / np.maximum(np.abs(Hcl_n), 1e-300) * 1e9}
        else:
            m["noise_rms_uv"] = AC.integrate_noise(fn, So) * 1e6                             # 开环输出噪声
            m["noise_closed"] = 0.0
        if curves:
            res.curves["noise"] = {"f": fn, "en_nv": en * 1e9, "so_nv2": np.sqrt(np.maximum(So, 0.0)) * 1e9}

    # ---------------- 摆幅、共模范围、压摆率
    res.topo = TOPO.describe(circ, d)
    m["sr_v_us"] = res.topo.get("slew_rate") * 1e-6 if res.topo.get("slew_rate") else None
    if swing_:
        sw = output_swing(circ, process, d, out_nodes[0])
        if diff_out:
            sw2 = output_swing(circ, process, d, out_nodes[1])
            sw["swing_v"] += sw2["swing_v"] if sw.get("swing_v") is not None and sw2.get("swing_v") is not None else 0.0
        res.swing.update(sw)
        m["swing_v"] = sw.get("swing_v")
        m["vout_lo_v"], m["vout_hi_v"] = sw.get("vout_lo_v"), sw.get("vout_hi_v")
        if len(ins) >= 2:
            res.swing.update(input_cm_range(circ, process, d, ins))
        m["icmr_lo_v"], m["icmr_hi_v"] = res.swing.get("icmr_lo_v"), res.swing.get("icmr_hi_v")
    if bias_windows:
        from .bias import bias_windows as _bw
        res.bias_windows = _bw(circ, process, d, skip={s.lower() for s in ins} | ({sup.lower()} if sup else set()))

    res.goals, res.residual = _goals(m, circ.goals, res)
    return res


def _dev(m, o):
    return {"name": m.name, "type": o.type, "w": m.w, "l": m.l, "nf": m.nf, "m": m.m, "d": m.d, "g": m.g, "s": m.s, "b": m.b,
            "vgs": o.vgs, "vds": o.vds, "vsb": o.vsb, "vth": o.vth, "vov": o.vov, "id": o.id, "id_signed": o.id_signed,
            "region": o.region, "region_cn": o.region_cn, "sat_margin_mv": o.sat_margin * 1e3,
            "gm": o.gm, "gds": o.gds, "gmb": o.gmb, "ro": o.r0, "gain": o.gain, "ft_hz": o.ft,
            "cgs": o.cgs, "cgd": o.cgd, "cgb": o.cgb, "cdb": o.cdb, "csb": o.csb,
            "sn_th": o.sn_th, "sn_fl": o.sn_fl, "vdsat": o.vdsat}


def _pz(s):
    return {"real": float(s.real), "imag": float(s.imag), "f_hz": float(abs(s) / TWO_PI), "rh": bool(s.real > 0)}


# ---------------------------------------------------------------- 目标与残差
_DB_LIKE = ("_db", "_deg", "_pct")


def goal_residual(name: str, value, op: str, target: float) -> tuple[bool, float]:
    """单个目标的 (达成?, 归一化残差)。dB/角度类每 10 记 1，其余按相对偏差。"""
    if value is None or not math.isfinite(value):
        return False, 1.0
    if op == "range":
        lo, hi = target
        scale = 10.0 if name.endswith(_DB_LIKE) else max(abs(lo), abs(hi), 1e-12)
        gap = max(lo - value, value - hi, 0.0)
        return gap == 0.0, gap / scale
    scale = 10.0 if name.endswith(_DB_LIKE) else max(abs(target), 1e-12)
    if op == "min":                                     # 要求 ≥ target
        gap = target - value
    elif op == "max":                                   # 要求 ≤ target
        gap = value - target
    else:                                               # target：要求 = target
        gap = abs(value - target)
        return gap <= 1e-9 * scale + 1e-12, gap / scale
    return gap <= 0.0, max(0.0, gap) / scale


def goal_target(g):
    return (g["lo"], g["hi"]) if g["op"] == "range" else g.get("target", g.get("value"))


def goal_text(name, g):
    target = goal_target(g)
    if g["op"] == "range":
        return f"∈ [{_fmt(name, target[0])}, {_fmt(name, target[1])}]"
    return {"min": "≥", "max": "≤", "target": "="}[g["op"]] + " " + _fmt(name, target)


def _goals(metrics: dict, goals: dict, res: Analysis) -> tuple[dict, float]:
    out, total = {}, 0.0
    for name, g in goals.items():
        v = metric_in(metrics, name)
        ok, r = goal_residual(name.lower(), v, g["op"], goal_target(g))
        out[name] = {"value": v, "op": g["op"], "target": g["value"], "ok": ok, "residual": r, "weight": g.get("weight", 1.0)}
        if g["op"] == "range":
            out[name].update(lo=g["lo"], hi=g["hi"])
        total += r * g.get("weight", 1.0)
    return out, total
