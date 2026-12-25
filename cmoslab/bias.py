"""偏置与小信号的互相影响：把“偏置决定小信号参数”量化成可以查的数。

* :func:`device_sensitivity`   同一只管子，Vgs、Vds、Vsb 变一点，gm、gds、gmb、Cgs、Cgd 各变多少（∂ln x/∂V）。
* :func:`dc_sensitivity`       工作点对独立源的灵敏度 dV(节点)/dE(源)、dV/dI(源)。
* :func:`bias_windows`         每个偏置电压能调多宽而不让原本饱和的管子退出饱和。
* :func:`gain_elasticities`    直流增益对每只管子的 gm、gds、gmb 的弹性（伴随法，两次求解得到全部）。
* :func:`metric_sensitivities` 设计变量动 1%，各项指标动多少（给优化器和人工智能选旋钮用）。
"""
from __future__ import annotations

import math

import numpy as np
from scipy import linalg as sla

from . import dc as DC
from . import mosfet as MF
from . import process as P
from .netlist import GROUND
from .units import eng

DEFAULT_METRICS = ("gain_db", "gbw_hz", "pm_deg", "gm_db", "power_uw", "margin_min_mv", "rout_ohm", "p1_hz", "p2_hz",
                   "idd_ua", "area_um2")                # 只放快速分析就算得出的指标（摆幅、噪声、阶跃不在其中）


def _sat_devices(ops, id_min=1e-9):
    return [o.name.lower() for o in ops if o.region == "saturation" and o.id > id_min]


# ---------------------------------------------------------------- 器件：偏置 → 小信号参数
def device_sensitivity(circ, d, process=None, dv=2e-3) -> list:
    """每只导通管子的 gm、gds、gmb、Cgs、Cgd 对 Vgs、Vds、Vsb 的对数灵敏度 ∂ln(x)/∂V（单位 1/V）。

    中心差分；步长跨过区域边界时改用区域内的单侧差分。平方律下的对照值：
    ∂ln gm/∂Vgs = 1/Vov（强反型），gm = β·Vov 时 ∂ln gm/∂Vds 来自 λ；亚阈值时 gm = Id/(nVT)，∂ln gm/∂Vgs = 1/(nVT)。
    """
    process = process or (d.sys.process if getattr(d, "sys", None) is not None else P.load(circ.process_name))
    temp = float(circ.options.get("temp", process.temp_c))
    rows = []
    for m, o in zip(circ.moses, d.ops):
        if o.id <= 0 or o.gm <= 0:
            continue
        mdl = process.model(m.type).at(m.l)

        def at(vd, vg, vs, vb):
            return MF.operate(mdl, m.type, m.w, m.l, vd, vg, vs, vb, m.nf, m.m, m.ad, m.as_, m.pd, m.ps, temp)

        vd, vg, vs, vb = o.vd, o.vg, o.vs, o.vb
        sg = -1.0 if m.type == "pmos" else 1.0              # 按 |Vgs|、|Vds|、|Vsb| 的幅值扰动
        probes = (("vgs", at(vd + sg * dv, vg + sg * dv, vs, vb), at(vd - sg * dv, vg - sg * dv, vs, vb)),
                  ("vds", at(vd + sg * dv, vg, vs, vb), at(vd - sg * dv, vg, vs, vb)),
                  ("vsb", at(vd, vg, vs, vb - sg * dv), at(vd, vg, vs, vb + sg * dv)))
        row = {"name": m.name, "type": m.type, "region": o.region, "vgs": o.vgs, "vds": o.vds, "vsb": o.vsb, "vov": o.vov,
               "gm": o.gm, "gds": o.gds}
        for key in ("gm", "gds", "gmb", "cgs", "cgd"):
            base = getattr(o, key)
            if base <= 0:
                continue
            for pname, hi, lo in probes:
                xhi, xlo = getattr(hi, key), getattr(lo, key)
                ok_hi, ok_lo = hi.region == o.region and xhi > 0, lo.region == o.region and xlo > 0
                if ok_hi and ok_lo:
                    val = (math.log(xhi) - math.log(xlo)) / (2.0 * dv)
                elif ok_hi:
                    val = math.log(xhi / base) / dv
                elif ok_lo:
                    val = math.log(base / xlo) / dv
                else:
                    val = None
                row[f"dln_{key}_d{pname}"] = val
        rows.append(row)
    return rows


# ---------------------------------------------------------------- 工作点：对独立源的灵敏度
def dc_sensitivity(d) -> dict:
    """{源名: {"unit": "V/V" 或 "V/A", "nodes": {节点: dV/d源}}}。共模反馈驱动的源不是独立量，跳过。"""
    sys_, x, circ = d.sys, d.x, d.circ
    if sys_ is None or not d.converged:
        return {}
    _, J = sys_.assemble(x, DC.GMIN_FINAL, 1.0, d.overrides)
    try:
        lu = sla.lu_factor(J)
    except np.linalg.LinAlgError:
        return {}
    out = {}
    for e in circ.elems:
        name = e.name.lower()
        dr = np.zeros(sys_.N)
        if e.kind == "V":
            if name in sys_.drives:
                continue
            dr[sys_.branch[name]] = -1.0                       # 支路方程 v(a) − v(b) − E 对 E 的偏导
        elif e.kind == "I":
            ia, ib = circ.idx(e.nodes[0]), circ.idx(e.nodes[1])
            if ia is not None:
                dr[ia] = 1.0
            if ib is not None:
                dr[ib] = -1.0
        else:
            continue
        dx = sla.lu_solve(lu, -dr)
        out[e.name] = {"unit": "V/V" if e.kind == "V" else "V/A",
                       "nodes": {n: float(dx[i]) for i, n in enumerate(circ.nodes)},
                       "source_current": float(dx[sys_.branch[name]]) if e.kind == "V" else None}
    return out


# ---------------------------------------------------------------- 偏置窗口
def bias_windows(circ, process, d, skip=(), step_v=0.01, span_v=1.5, tol=1e-3) -> dict:
    """每个偏置电压源的可调范围：直流收敛、且原本饱和的管子仍保持饱和。先粗扫，再二分到 ``tol``。

    ``skip`` 里放不想动的源（输入、电源）。
    """
    if not d.converged or d.sys is None:
        return {}
    skip = {s.lower() for s in skip} | set(d.sys.drives)
    keep = set(_sat_devices(d.ops))
    sys_ = DC.DCSystem(circ, process, cmfb=False)
    nb = circ.n + len(sys_.branch)
    res = {}
    for e in circ.elems:
        name = e.name.lower()
        if e.kind != "V" or name in skip:
            continue
        info = {"nominal": float(e.dc), "unit": "V"}

        def ov(v):
            o = dict(d.overrides)
            o[name] = float(v)
            return o

        for direction, key in ((1.0, "hi"), (-1.0, "lo")):
            x = np.zeros(sys_.N)
            x[:nb] = d.x[:nb]
            xg, last_good, first_bad, why = x.copy(), float(e.dc), None, "超出扫描范围"
            v = float(e.dc)
            for _ in range(int(span_v / step_v)):
                v += direction * step_v
                xn, ok, _, _ = sys_.newton(x, DC.GMIN_FINAL, 1.0, ov(v))
                if not ok:
                    xn, ok, _, _, _ = sys_.solve(x, ov(v))
                if not ok:
                    first_bad, why = v, "直流无解"
                    break
                ops = DC.operating_points(sys_, xn)
                bad = next((o for o in ops if o.name.lower() in keep and o.sat_margin < 0.0), None)
                if bad is not None:
                    first_bad, why = v, f"{bad.name} 退出饱和"
                    break
                x, xg, last_good = xn, xn.copy(), v
            if first_bad is not None:
                a, b = last_good, first_bad
                for _ in range(14):
                    if abs(b - a) < tol:
                        break
                    mid = 0.5 * (a + b)
                    xn, ok, _, _ = sys_.newton(xg, DC.GMIN_FINAL, 1.0, ov(mid))
                    if not ok:
                        xn, ok, _, _, _ = sys_.solve(xg, ov(mid))
                    good = ok and all(o.sat_margin >= 0.0 for o in DC.operating_points(sys_, xn) if o.name.lower() in keep)
                    if good:
                        a, xg = mid, xn.copy()
                    else:
                        b = mid
                info[key], info[key + "_why"] = a, why
            else:
                info[key], info[key + "_why"] = last_good, why
        if info.get("hi") is not None and info.get("lo") is not None:
            info["width"] = info["hi"] - info["lo"]
        res[e.name] = info
    return res


# ---------------------------------------------------------------- 增益的来源
def gain_elasticities(L, ops, outs, source: str) -> dict:
    """直流增益 H 对每只管子 gm、gds、gmb 的弹性 E = ∂ln H/∂ln p（伴随法：正向、伴随各解一次）。

    读法：E(gm_k) = +1 表示这只管子是“放大管”（H ∝ gm）；E(gds_k) = −0.5 表示它的 ro 提供一半的输出电阻。
    所有弹性之和就是 H 对全部小信号参数的一阶展开，可以用来归因“增益为什么变了”。
    """
    x = L.solve(0.0, L.source_vector(source))
    H = L.out_value(x, outs, excited=source)
    c = L.out_vector(outs)
    try:
        y = np.linalg.solve(L.G.T, c)
    except np.linalg.LinAlgError:
        return {"gain": H, "devices": []}
    u = L.S.T @ y                                         # 全尺寸伴随向量
    circ = L.circ
    by = {o.name.lower(): o for o in ops}
    rows = []
    for m in circ.moses:
        o = by.get(m.name.lower())
        if o is None:
            continue
        vd, vs, vg, vb = (L.v(x, n, excited=source) for n in (m.d, m.s, m.g, m.b))
        ud = 0.0 if m.d == GROUND else u[L.ai[m.d]]
        us = 0.0 if m.s == GROUND else u[L.ai[m.s]]
        drop = ud - us
        row = {"name": m.name}
        for key, ctrl in (("gm", vg - vs), ("gds", vd - vs), ("gmb", vb - vs)):
            p = getattr(o, key)
            if p and H:
                row[key] = float((-(drop * ctrl) * p / H).real)
            else:
                row[key] = 0.0
        rows.append(row)
    return {"gain": H, "devices": rows}


# ---------------------------------------------------------------- 指标对设计变量的灵敏度
def metric_sensitivities(nl, names=None, values=None, process=None, metrics=DEFAULT_METRICS, rel=0.02) -> dict:
    """指标对设计变量的对数灵敏度 S[i][j] = Δm_i / Δln(v_j)（中心差分，相对步长 ``rel``）。

    读法：S = +8 表示变量增大 e 倍（约 +174%）指标上升 8 个单位；对无量纲指标（dB、°）就是“每个 e 倍变化多少 dB”。
    电路不收敛或指标缺失记 nan。
    """
    from . import metrics as MT
    process = nl.resolve_process(process)
    values = {k: float(v) for k, v in {**nl.params, **(values or {})}.items()}
    names = [nl.canon(n) for n in (names or list(nl.variables))]
    names = [n for n in names if not getattr(nl.variables.get(n), "locked", False)]
    metrics = list(metrics)
    kw = dict(fast=True, curves=False, swing=False, step=False, noise=False)

    def evaluate(vals):
        r = MT.analyze(nl, vals, process, **kw)
        return [float(v) if r.ok and (v := MT.metric_in(r.metrics, k)) is not None else float("nan") for k in metrics], r

    base, r0 = evaluate(values)
    S, okp, steps = [], [], {}
    for n in names:
        v0 = values[n]
        var = nl.variables.get(n)
        log = True if var is None else var.log
        if log:                                             # 对数变量：相对步长，结果按“每 ln(变量)”计
            h, xp, xm = rel, v0 * math.exp(rel), v0 * math.exp(-rel)
        else:                                               # 线性变量（电压偏置等）：范围长度的 1%
            span = (var.hi - var.lo) if var is not None and var.lo is not None and var.hi is not None else max(abs(v0), 1e-9)
            h, xp, xm = max(0.01 * span, 1e-6 * max(abs(v0), 1e-12)), v0 + max(0.01 * span, 1e-12), v0 - max(0.01 * span, 1e-12)
        steps[n] = {"log": log, "h": h}
        row, oks = [], []
        for x in (xp, xm):
            v = dict(values)
            v[n] = x
            try:
                m, r = evaluate(v)
                oks.append(r.ok)
            except Exception:                               # noqa: BLE001
                m, oks = [float("nan")] * len(metrics), oks + [False]
            row.append(m)
        S.append([(a - b) / (2.0 * h) for a, b in zip(row[0], row[1])])
        okp.append(all(oks))
    return {"metrics": metrics, "names": names, "S": S, "base": base, "ok": okp, "rel": rel, "steps": steps}


def sensitivity_text(sens: dict, top: int = 4) -> str:
    """把指标灵敏度排成“每个指标最受哪几个变量影响”的文字。"""
    if not sens["names"]:
        return "（没有可调变量）"
    L, how = [], {}
    for j, n in enumerate(sens["names"]):
        st = sens.get("steps", {}).get(n)
        how[n] = f"{n}×e" if (st is None or st["log"]) else f"{n}+{eng(st['h'], _var_unit(n, 'V'))}"
    for i, mk in enumerate(sens["metrics"]):
        pairs = [(sens["S"][j][i], n) for j, n in enumerate(sens["names"]) if sens["ok"][j] and math.isfinite(sens["S"][j][i])]
        pairs.sort(key=lambda t: -abs(t[0]))
        base = sens["base"][i]
        if pairs:
            L.append(f"  {mk} = {base:.4g}：" + "，".join(f"{how[n]}→{v:+.3g}" for v, n in pairs[:top] if v != 0))
        else:
            L.append(f"  {mk} = {base:.4g}：—")
    return ("指标灵敏度（对数变量：增大 e 倍的变化量；线性变量：每 +步长的变化量）：\n" + "\n".join(L))


def _var_unit(name: str, default: str) -> str:
    n = name.lower()
    if n.endswith("_v") or "vb" in n or "vref" in n or "vcm" in n:
        return "V"
    if n.endswith("_a") or "iss" in n or n.endswith("_i"):
        return "A"
    return default


def windows_text(wins: dict) -> str:
    if not wins:
        return "（没有可分析的偏置源）"
    L = ["偏置窗口（原本饱和的管子保持饱和的范围）："]
    for name, w in wins.items():
        L.append(f"  {name} = {w['nominal']:.3f} V → [{eng(w.get('lo'), 'V')}, {eng(w.get('hi'), 'V')}]"
                 f"（下限：{w.get('lo_why', '')}；上限：{w.get('hi_why', '')}）")
    return "\n".join(L)


# ---------------------------------------------------------------- 偏置自愈
def repair_bias(nl, values, process, bounds: dict, *, passes: int = 1, coarse: int = 7, d0=None, tol: float = 1e-3,
                ref: dict | None = None) -> dict:
    """只动电压型偏置变量，把“最差的饱和余量”调到它的平台中点：离两边掉出饱和的地方一样远。

    用来救“尺寸变了、原来的偏置电压不再合适”的设计点：比如两级运放第二级的电流源栅压，
    窗口只有几十毫伏，尺寸一变就掉出饱和。做法：从当前值出发热启动向两侧粗扫，找出余量最高的那段，
    再二分出这段的上下边界，取中点。每一步只重解直流（同一个方程组，源值用 overrides 改）。
    ``bounds``: {变量名: (lo, hi)}，只处理驱动电压源的变量；``d0`` 可以传入这组参数已有的直流解；
    ``ref`` = {器件名: 参考电流}，这些原本导通的管子必须仍导通（电流 ≥ 10% 参考）且饱和。
    返回 {"values", "margin", "converged", "changed": {变量: (旧值, 新值)}, "worst", "window": {变量: (下边界, 上边界)}}。
    """
    values = dict(values)
    src_of = {}
    for pe in nl.elems:
        if pe.kind == "V":
            for v in nl.depends(pe.name):
                src_of.setdefault(nl.canon(v), pe.name.lower())
    d = d0 if d0 is not None else DC.solve_dc(nl.resolve(values, process), process)
    changed, worst, window = {}, "", {}

    def margin_of(x, ok):
        if not ok or d.sys is None:
            return -1.0, ""
        ops = [o for o in DC.operating_points(d.sys, x, caps=False) if (ref is None and o.id > 1e-9) or (ref is not None and o.name.lower() in ref)]
        if not ops:
            return 1.0, ""
        w = min(ops, key=lambda o: (-1.0 if o.region == "cutoff" else o.sat_margin))
        return (-1.0 if w.region == "cutoff" else w.sat_margin), w.name

    best_margin, worst = margin_of(d.x, d.converged)
    names = [nl.canon(n) for n in bounds if nl.canon(n) in src_of]
    if not names or d.sys is None:
        return {"values": values, "margin": best_margin, "converged": d.converged, "changed": changed, "worst": worst, "window": window}
    for _ in range(passes):
        for name in names:
            src = src_of[name]
            bl, bh = bounds.get(name, bounds.get(name.lower()))
            lo, hi = min(float(bl), float(bh)), max(float(bl), float(bh))
            cur = float(values.get(name, nl.params[name]))
            state = {"x": d.x.copy() if d.converged else d.sys.x0}
            cache = {}

            def key_of(v):
                return round(min(max(float(v), lo), hi), 9)       # 统一成 Python float，避免 numpy 标量做键

            def f(v):
                v = min(max(float(v), lo), hi)
                key = key_of(v)
                if key in cache:
                    return cache[key][0]
                ov = dict(d.overrides)
                ov[src] = v
                xn, ok, _, _ = d.sys.newton(state["x"], DC.GMIN_FINAL, 1.0, ov, maxit=40, vtol=1e-6)
                m, w = margin_of(xn, ok)
                cache[key] = (m, xn, ok, w, v)
                if ok:                                   # 用收敛的解做下一步的热启动（网格点从当前值向两侧走，跳得不大）
                    state["x"] = xn.copy()
                return m

            grid = list(np.linspace(lo, hi, max(coarse, 3)))
            k0 = int(np.argmin([abs(g - cur) for g in grid]))
            f(grid[k0])
            for k in sorted(range(len(grid)), key=lambda k: (abs(k - k0), k)):
                f(grid[k])
            mk = [cache[key_of(g)][0] for g in grid]
            top = max(mk)
            good = [m >= top - tol for m in mk]
            runs, st = [], None                             # 余量最高的那几段，取包含峰值且最长的一段
            for k, gflag in enumerate(good + [False]):
                if gflag and st is None:
                    st = k
                elif not gflag and st is not None:
                    runs.append((st, k - 1))
                    st = None
            i0, i1 = max(runs, key=lambda r: (max(mk[r[0]:r[1] + 1]) >= top - 1e-12, r[1] - r[0])) if runs else (k0, k0)

            def edge(v_bad, v_ok):
                for _ in range(5):
                    mid = 0.5 * (v_bad + v_ok)
                    if f(mid) >= top - tol:
                        v_ok = mid
                    else:
                        v_bad = mid
                return 0.5 * (v_bad + v_ok)

            lo_e = lo if i0 == 0 or not good[i0] else edge(grid[i0 - 1], grid[i0])
            hi_e = hi if i1 == len(grid) - 1 or not good[i1] else edge(grid[i1 + 1], grid[i1])
            v_c = min(max(0.5 * (lo_e + hi_e), lo), hi)
            f(v_c)
            m, xn, ok, w, v = cache[key_of(v_c)]
            if m > best_margin + 1e-6 or (ok and not d.converged):
                if abs(v - cur) > 1e-12:
                    changed[name] = (cur, v)
                    values[name] = v
                best_margin, worst = m, w
                d.x, d.converged = xn.copy(), ok
                d.overrides = dict(d.overrides, **{src: v})
            window[name] = (lo_e, hi_e)
    return {"values": values, "margin": best_margin, "converged": d.converged, "changed": changed, "worst": worst, "window": window}
