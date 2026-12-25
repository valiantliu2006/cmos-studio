"""参数扫描：让一个变量扫过一串值（或两个变量扫一张网格），每个点都重走
“解直流 → 在工作点上重新线性化 → 算指标”，同时记下每只管子的工作点。

这样能直接看到“偏置一变，小信号参数怎么变，指标又怎么变”：

* :func:`sweep`        一个变量一串值（电流、W、L、电容、偏置电压……）；
* :func:`sweep2`       两个变量的网格，看一个指标（比如相位裕度）的分布；
* :func:`dc_sweep`     大信号直流传输曲线（扫输入，看输出和每只管子的区域）；
* :func:`device_sweep` 单管的 Id–Vgs、gm、gds、ro 曲线（工艺卡的“参数图”）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import dc as DC
from . import metrics as MT
from . import mosfet as MF
from . import process as P
from .units import eng

_DEV_KEYS = ("region", "region_cn", "id", "gm", "gds", "gmb", "vov", "vds", "sat_margin_mv", "ro", "cgs", "cgd")


@dataclass
class Sweep:
    variable: str
    values: list
    points: list                       # [{value, ok, metrics, devices, message, values}]
    base: dict = field(default_factory=dict)
    curves: dict = field(default_factory=dict)       # {"f": [...], "mag_db": [[...], ...], "labels": [...]}
    title: str = ""

    def metric(self, name: str) -> np.ndarray:
        return np.array([float(p["metrics"].get(name)) if p["ok"] and p["metrics"].get(name) is not None else np.nan
                         for p in self.points])

    def device(self, name: str, key: str) -> np.ndarray:
        name = name.lower()
        return np.array([float(p["devices"][name][key]) if p["ok"] and name in p["devices"] and p["devices"][name].get(key) is not None
                         else np.nan for p in self.points])

    def best(self, metric: str, op: str = "max") -> dict:
        y = self.metric(metric)
        if np.all(np.isnan(y)):
            return {}
        i = int(np.nanargmax(y) if op == "max" else np.nanargmin(y))
        return self.points[i]

    def to_dict(self) -> dict:
        return {"variable": self.variable, "values": list(self.values), "base": dict(self.base), "title": self.title,
                "points": [{k: v for k, v in p.items()} for p in self.points],
                "curves": {k: (np.asarray(v).tolist() if isinstance(v, np.ndarray) else v) for k, v in self.curves.items()}}

    def text(self, metrics=("gain_db", "gbw_hz", "pm_deg", "power_uw", "margin_min_mv"), rows: int = 13) -> str:
        """扫描摘要：抽样列表 + 单调性 + 极值点。"""
        metrics = [m for m in metrics if any(m in p["metrics"] for p in self.points if p["ok"])]
        nok = sum(p["ok"] for p in self.points)
        L = [f"扫描 {self.variable}：{len(self.values)} 点，{nok} 点收敛" + (f"，{len(self.values) - nok} 点不收敛" if nok < len(self.values) else "")]
        idx = np.unique(np.linspace(0, len(self.values) - 1, min(rows, len(self.values))).round().astype(int))
        L.append(f"  {self.variable:>11}" + "".join(f"{m:>16}" for m in metrics) + "   状态")
        for i in idx:
            p = self.points[i]
            L.append(f"  {eng(self.values[i]):>11}" + "".join(f"{MT._fmt(m, p['metrics'].get(m)):>16}" for m in metrics)
                     + f"   {'✓' if p['ok'] else '✗ ' + (p['message'] or '')[:40]}")
        for m in metrics:
            y = self.metric(m)
            if np.sum(~np.isnan(y)) >= 3 and math.isfinite(np.nanmax(y) - np.nanmin(y)):
                lo_i, hi_i = int(np.nanargmin(y)), int(np.nanargmax(y))
                L.append(f"  {m}：最小 {MT._fmt(m, y[lo_i])}（{self.variable} = {eng(self.values[lo_i])}），"
                         f"最大 {MT._fmt(m, y[hi_i])}（{self.variable} = {eng(self.values[hi_i])}）")
        return "\n".join(L)


@dataclass
class Grid:
    xlabel: str
    ylabel: str
    x: list
    y: list
    z: np.ndarray                     # [ix, iy]
    ok: np.ndarray
    metric: str
    extra: dict = field(default_factory=dict)
    messages: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"x": list(self.x), "y": list(self.y), "z": self.z.tolist(), "ok": self.ok.tolist(), "metric": self.metric,
                "xlabel": self.xlabel, "ylabel": self.ylabel,
                "extra": {k: (np.asarray(v).tolist() if isinstance(v, np.ndarray) else v) for k, v in self.extra.items()},
                "messages": dict(self.messages)}

    def text(self) -> str:
        head = self.xlabel + " ＼ " + self.ylabel
        L = [f"网格 {self.metric}：行 = {self.xlabel}，列 = {self.ylabel}（✗ = 该点不收敛或无此指标）"]
        L.append(f"  {head:>16}" + "".join(f"{eng(v):>11}" for v in self.y))
        for i, xv in enumerate(self.x):
            L.append(f"  {eng(xv):>16}" + "".join(
                f"{MT._fmt(self.metric, self.z[i, j]):>11}" if self.ok[i, j] else f"{'✗':>11}" for j in range(len(self.y))))
        if self.ok.any():
            zz = np.where(self.ok, self.z, np.nan)
            i, j = np.unravel_index(np.nanargmax(zz), zz.shape)
            k, l = np.unravel_index(np.nanargmin(zz), zz.shape)
            L.append(f"  最大 {MT._fmt(self.metric, self.z[i, j])} 在 {self.xlabel} = {eng(self.x[i])}，{self.ylabel} = {eng(self.y[j])}；"
                     f"最小 {MT._fmt(self.metric, self.z[k, l])} 在 {self.xlabel} = {eng(self.x[k])}，{self.ylabel} = {eng(self.y[l])}")
        return "\n".join(L)


def _values(nl, name: str, values, lo, hi, n, log) -> list:
    """扫描点：给了 values 就用它；否则用变量自己的范围，再没有就在当前值两侧各取 5 倍。"""
    if values is not None:
        return [float(v) for v in np.atleast_1d(values)]
    var = nl.variables.get(name)
    lo = lo if lo is not None else (var.lo if var else None)
    hi = hi if hi is not None else (var.hi if var else None)
    v0 = float(nl.params[name])
    lo = v0 / 5.0 if lo is None else float(lo)
    hi = v0 * 5.0 if hi is None else float(hi)
    if log is None:
        log = var.log if var is not None else (v0 > 0 and hi / max(lo, 1e-300) > 4.0)
    if lo > hi:
        lo, hi = hi, lo
    n = max(int(n), 2)
    if log and lo > 0:
        return list(np.geomspace(lo, hi, n))
    return list(np.linspace(lo, hi, n))


def sweep(nl, variable: str, values=None, *, lo=None, hi=None, n: int = 21, log=None, process=None,
          full: bool = False, curves: bool = False, base=None, title: str = "") -> Sweep:
    """扫一个变量。``full=True`` 每点都做完整分析（阶跃、噪声、摆幅），否则只算核心指标。"""
    process = nl.resolve_process(process)
    name = nl.canon(variable)
    vals = _values(nl, name, values, lo, hi, n, log)
    values0 = {k: float(v) for k, v in {**nl.params, **(base or {})}.items()}
    kw = dict(fast=not full, curves=curves, swing=full, step=full, noise=full)
    pts = []
    sw = Sweep(variable=name, values=vals, points=pts, base=values0, title=title or nl.title)
    for v in vals:
        x = dict(values0)
        x[name] = float(v)
        r = MT.analyze(nl, x, process, **kw)
        p = {"value": float(v), "ok": r.ok, "metrics": dict(r.metrics), "message": r.message or "；".join(r.warnings),
             "values": x, "devices": {d["name"].lower(): {k: d[k] for k in _DEV_KEYS} for d in r.devices}}
        pts.append(p)
        if curves and "bode" in r.curves:
            sw.curves.setdefault("f", np.asarray(r.curves["bode"]["f"]))
            sw.curves.setdefault("mag_db", []).append(np.asarray(r.curves["bode"]["mag_db"]))
            sw.curves.setdefault("phase", []).append(np.asarray(r.curves["bode"]["phase"]))
            sw.curves.setdefault("labels", []).append(float(v))
    return sw


def sweep2(nl, var1: str, values1, var2: str, values2, *, metric: str, process=None, base=None, full=False,
           keep: tuple = ()) -> Grid:
    """两个变量的网格，记录一个指标；``keep`` 里再放几个想一起看的指标。"""
    process = nl.resolve_process(process)
    n1, n2 = nl.canon(var1), nl.canon(var2)
    v1 = _values(nl, n1, values1, None, None, 11, None)
    v2 = _values(nl, n2, values2, None, None, 11, None)
    values0 = {k: float(v) for k, v in {**nl.params, **(base or {})}.items()}
    kw = dict(fast=not full, curves=False, swing=full, step=full, noise=full)
    z = np.full((len(v1), len(v2)), np.nan)
    ok = np.zeros_like(z, dtype=bool)
    extra = {k: np.full(z.shape, np.nan) for k in keep}
    msgs = {}
    for i, a in enumerate(v1):
        for j, b in enumerate(v2):
            x = dict(values0)
            x[n1], x[n2] = float(a), float(b)
            r = MT.analyze(nl, x, process, **kw)
            if r.ok:
                if r.metrics.get(metric) is not None:
                    z[i, j] = r.metrics[metric]
                    ok[i, j] = True
                for k in keep:
                    if r.metrics.get(k) is not None:
                        extra[k][i, j] = r.metrics[k]
            if r.message or r.warnings:
                msgs[f"{i},{j}"] = r.message or "；".join(r.warnings)
    return Grid(n1, n2, v1, v2, z, ok, metric, extra, msgs)


# ---------------------------------------------------------------- 大信号
def dc_sweep(nl, source: str, values=None, *, lo=None, hi=None, n: int = 121, process=None, base=None) -> dict:
    """扫一个独立电压源（通常是输入），得到输出的直流传输曲线和每只管子沿途的区域。"""
    process = nl.resolve_process(process)
    values0 = {k: float(v) for k, v in {**nl.params, **(base or {})}.items()}
    circ = nl.resolve(values0, process)
    e = circ.elem(source)
    if e.kind != "V":
        raise ValueError(f"{source!r} 不是电压源")
    src = e.name.lower()
    if values is None:
        lo = 0.0 if lo is None else float(lo)
        hi = float(process.vdd) if hi is None else float(hi)
        vals = list(np.linspace(lo, hi, max(int(n), 2)))
    else:
        vals = [float(v) for v in np.atleast_1d(values)]
    d = DC.solve_dc(circ, process)
    sys_ = DC.DCSystem(circ, process, cmfb=bool(circ.cmfb))
    x0 = d.x if d.converged and len(d.x) == sys_.N else None
    pts = DC.dc_transfer(sys_, src, vals, x0=x0, overrides=d.overrides if d.converged else None)
    outs = [o.lower() for o in circ.outs if o.lower() != "0"]
    res = {"source": e.name, "values": vals, "ok": [bool(p["ok"]) for p in pts], "outputs": outs,
           "vout": {o: [float(p["x"][circ.idx(o)]) if p["ok"] else np.nan for p in pts] for o in outs},
           "nodes": {nd: [float(p["x"][circ.idx(nd)]) if p["ok"] else np.nan for p in pts] for nd in circ.nodes},
           "devices": {}}
    for i, m in enumerate(circ.moses):
        res["devices"][m.name] = {k: [getattr(p["ops"][i], k) if p["ok"] else np.nan for p in pts]
                                  for k in ("id", "gm", "gds", "vov", "vds", "sat_margin", "region")}
    return res


# ---------------------------------------------------------------- 单管
def device_sweep(process, type_: str, w: float, l: float, *, sweep: str = "vgs", values=None, vds=None, vgs=None,
                 vsb: float = 0.0, n: int = 81, nf: float = 1.0) -> dict:
    """单管特性曲线。``sweep="vgs"``：固定 Vds 扫 Vgs（Id、gm、gds、Cgs）；``sweep="vds"``：固定 Vgs 扫 Vds（输出特性）。
    电压都按幅值给（PMOS 的源极接 Vdd）。"""
    proc = process if isinstance(process, P.Process) else P.load(process)
    mdl = proc.model(type_).at(l)
    rail = 0.0 if type_ == "nmos" else float(proc.vdd)
    sgn = 1.0 if type_ == "nmos" else -1.0

    def op(vds_, vgs_, vsb_):
        return MF.operate(mdl, type_, w, l, rail + sgn * vds_, rail + sgn * vgs_, rail, rail - sgn * vsb_, nf)

    out = {"type": type_, "w": w, "l": l, "vth0": mdl.vth0, "kp": mdl.kp, "process": proc.name}
    if sweep == "vgs":
        vv = np.linspace(0.0, float(proc.vdd), n) if values is None else np.atleast_1d(values)
        vds0 = 0.5 * float(proc.vdd) if vds is None else float(vds)
        ops = [op(vds0, float(v), vsb) for v in vv]
        out.update(x="vgs", x_values=vv.tolist(), vds=vds0, vsb=vsb, cgs=[o.cgs for o in ops], cgd=[o.cgd for o in ops])
    elif sweep == "vds":
        vv = np.linspace(0.0, float(proc.vdd), n) if values is None else np.atleast_1d(values)
        vgs0 = (mdl.vth0 + 0.3) if vgs is None else float(vgs)
        ops = [op(float(v), vgs0, vsb) for v in vv]
        out.update(x="vds", x_values=vv.tolist(), vgs=vgs0, vsb=vsb, cdb=[o.cdb for o in ops], csb=[o.csb for o in ops])
    else:
        vv = np.linspace(0.0, float(proc.vdd), n) if values is None else np.atleast_1d(values)
        vgs0 = (mdl.vth0 + 0.3) if vgs is None else float(vgs)
        vds0 = 0.5 * float(proc.vdd) if vds is None else float(vds)
        ops = [op(vds0, vgs0, float(v)) for v in vv]
        out.update(x="vsb", x_values=vv.tolist(), vgs=vgs0, vds=vds0)
    out.update(id=[o.id for o in ops], gm=[o.gm for o in ops], gds=[o.gds for o in ops], gmb=[o.gmb for o in ops],
               ro=[(o.r0 if math.isfinite(o.r0) else None) for o in ops], region=[o.region for o in ops],
               vth=[o.vth for o in ops], vov=[o.vov for o in ops])
    return out
