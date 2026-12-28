"""设计优化：拉丁超立方粗扫描 → 偏置自愈 → 从最好的几个可行点出发做 Levenberg–Marquardt 迭代。

目标函数
    用户目标（网表 ``.goals`` 或调用时给）加隐含约束，全部写成归一化残差：

        r_i = w_i · max(0, 差距) / 尺度        （dB、°、% 类尺度取 10，其余取目标值本身）

    隐含约束（``constraints`` 可改）：标称设计里导通的管子在新的设计点上仍然导通、饱和余量 ≥ ``margin_min_mv``
    （默认 50 mV）、闭环没有右半平面极点、直流收敛。F = ½ Σ r_i²。

变量与坐标
    只动网表里没有 fixed / lock 的变量。每个变量归一化到 u ∈ [0, 1]：
    对数变量（W、L、电容、电流）u = ln(v/lo)/ln(hi/lo)；线性变量（电压偏置）u = (v − lo)/(hi − lo)。
    没写范围的变量取当前值的 1/5 … 5 倍（对数）或 ±25%（线性），结果里会注明。

步骤
    1. 拉丁超立方采样 n_scan 个点，逐点快速分析；尺寸变了以后偏置电压往往不再合适，
       所以对不可行的点先做“偏置自愈”（只动电压型偏置，把最差饱和余量调到可行平台的中点），再分类；
    2. 取目标函数最小、彼此又不太近的几个可行点作为起点；
    3. 每个起点做 LM：有限差分 Jacobian，(JᵀJ + λ·diag)·δ = −Jᵀr，步长出界就截到边界上；
       若有管子从饱和掉出去或直流变得不收敛，把步长折半重试，并记下是哪只管子（区域变化归因）；
    4. 输出最优解、迭代轨迹、粗扫描表、没达成的目标、顶在边界上的变量。
"""
from __future__ import annotations

import math
import time
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from . import bias as B
from . import metrics as MT
from . import process as P
from .units import eng, parse_value

# 这些指标（按词干）天然是“越小越好”；没写方向时按这个猜
_LOWER_STEMS = {"power", "idd", "cl_peaking", "cl_overshoot", "cl_settle", "cl_rise", "en_1k", "en_floor", "noise_rms",
                "flicker", "area", "noise_fmax"}


# ---------------------------------------------------------------- 问题定义
@dataclass
class Problem:
    nl: object
    process: object
    names: list                          # 要动的变量（规范写法）
    lo: np.ndarray                       # 数值单位下的范围
    hi: np.ndarray
    log: np.ndarray                      # 是否按对数坐标
    default_bounds: list                 # 用了默认范围的变量
    goals: dict                          # {指标: {"op": min/max/target, "value": 目标, "weight": 权重}}
    cons: dict                           # {"margin_min_mv": 50.0, "stable": True, "w_margin": 3.0, "w_stable": 2.0, "w_dc": 10.0}
    base: dict                           # 全部参数的起始值
    labels: list = field(default_factory=list)            # 残差向量的各分量名称
    ref: dict = field(default_factory=dict)               # {器件名: 参考电流}：标称设计里导通的管子，各处都必须仍导通
    bias_bounds: dict = field(default_factory=dict)       # {电压型偏置变量: (lo, hi)}，偏置自愈只动这些

    @property
    def n_hard(self) -> int:
        """残差向量里硬约束分量的个数（目标 + 饱和余量 + 闭环稳定 + 直流收敛）。"""
        return len(self.goals) + 2 + (1 if self.cons.get("stable", True) else 0)

    @property
    def n_soft(self) -> int:
        """软偏好分量的个数（目标余量 + 余量项 + 变量偏离起点）。"""
        return (len(self.goals) + 1 if float(self.cons.get("slack", 0.0)) > 0 else 0) + \
               (len(self.names) if float(self.cons.get("reg", 0.0)) > 0 else 0)

    def u(self, values: dict) -> np.ndarray:
        out = np.zeros(len(self.names))
        for j, n in enumerate(self.names):
            out[j] = self._u1(j, values.get(n, self.base[n]))
        return out

    def _u1(self, j: int, v: float) -> float:
        lo, hi = self.lo[j], self.hi[j]
        if self.log[j]:
            return math.log(max(v, lo * 1e-9) / lo) / math.log(hi / lo)
        return (v - lo) / (hi - lo)

    def v1(self, j: int, u: float) -> float:
        u = min(max(float(u), 0.0), 1.0)
        lo, hi = self.lo[j], self.hi[j]
        if self.log[j]:
            return lo * (hi / lo) ** u
        return lo + u * (hi - lo)

    def values(self, u, full: bool = False) -> dict:
        if full:
            x = dict(self.base)
            x.update({n: self.v1(j, u[j]) for j, n in enumerate(self.names)})
            return x
        return {n: self.v1(j, u[j]) for j, n in enumerate(self.names)}

    def bounds_text(self) -> list:
        out = []
        for j, n in enumerate(self.names):
            tag = "（默认范围）" if n in self.default_bounds else ""
            out.append(f"{n} = {eng(self.base[n])}，范围 [{eng(self.lo[j])}, {eng(self.hi[j])}]"
                       f"{'，对数坐标' if self.log[j] else '，线性坐标'}{tag}")
        return out


def _parse_goals(goals) -> dict:
    """接受 {"pm_deg": 60}（按指标名猜方向）、{"gain_db": ">= 60"}、"pm_deg >= 60" 字符串列表、{"op":…, "value":…}。"""
    out = {}
    items = goals.items() if isinstance(goals, dict) else [(None, g) for g in goals]
    for name, g in items:
        weight = 1.0
        if isinstance(g, str) and name is None:                  # "pm_deg >= 60"
            toks = g.replace(">=", " >= ").replace("<=", " <= ").replace("==", " = ").split()
            if len(toks) != 3:
                raise ValueError(f"目标写法：指标名 >= 值；收到 {g!r}")
            name, op, val = toks[0].lower(), toks[1], float(parse_value(toks[2]))
            op = {">=": "min", ">": "min", "<=": "max", "<": "max", "=": "target", "==": "target"}.get(op, op)
        elif isinstance(g, str):                                 # {"pm_deg": ">= 60"}
            parts = g.split()
            op = {">=": "min", ">": "min", "<=": "max", "<": "max", "=": "target", "==": "target"}.get(parts[0].lower(), parts[0].lower())
            val = float(parse_value(parts[1]))
        elif isinstance(g, dict):
            op = {"min": "min", "max": "max", "target": "target", "range": "range", ">=": "min", "<=": "max", "=": "target"}.get(
                str(g.get("op", "")).lower())
            if op is None:
                raise ValueError(f"目标 {name!r} 的 op 只能是 min / max / target / range（或 >=、<=、=）")
            weight = float(g.get("weight", 1.0))
            if not math.isfinite(weight) or weight <= 0:
                raise ValueError("目标权重必须为有限正数")
            if op == "range":
                lo, hi = float(g["lo"]), float(g["hi"])
                if not (math.isfinite(lo) and math.isfinite(hi) and lo <= hi):
                    raise ValueError(f"目标 {name!r} 的区间无效")
                out[name.lower()] = {"op": op, "lo": lo, "hi": hi, "value": lo/2 + hi/2, "weight": weight}
                continue
            val = g.get("value", g.get("target"))
        else:                                                    # {"gain_db": 60}
            op, val = None, float(g)
        name = name.lower()
        if op is None:
            stem = (MT.split_metric(name) or (name,))[0]
            lower = stem in _LOWER_STEMS
            op = "max" if lower else "min"
        val = float(val)
        if op not in ("min", "max", "target") or not math.isfinite(val):
            raise ValueError(f"目标 {name!r} 的方向或数值无效")
        out[name] = {"op": op, "value": val, "weight": weight}
    return out


def build_problem(nl, process=None, *, goals=None, variables=None, bounds=None, constraints=None, base=None) -> Problem:
    process = nl.resolve_process(process)
    base = {k: float(v) for k, v in {**nl.params, **(base or {})}.items()}
    g = _parse_goals(nl.goals or {})
    g.update(_parse_goals(goals or {}))
    if not g:
        raise ValueError("没有目标：在网表里写 .goals … .end，或调用时给 goals（例如 {'pm_deg >= 60', 'gain_db >= 60'}）")
    names = [nl.canon(n) for n in (variables or list(nl.variables))]
    locked = [n for n in names if getattr(nl.variables.get(n), "locked", False)]
    if locked:
        names = [n for n in names if n not in locked]
    if not names:
        raise ValueError("没有可调变量：在网表里用 tune 标出（例如 M1 … w=20u l=1u tune），或去掉 fixed / lock")
    n = len(names)
    lo, hi, log, defaults = np.zeros(n), np.zeros(n), np.zeros(n, dtype=bool), []
    for j, name in enumerate(names):
        var = nl.variables.get(name)
        b = (bounds or {}).get(name) or (bounds or {}).get(name.lower()) or (bounds or {}).get(name.upper())
        if b is not None:
            a_, b_ = float(b[0]), float(b[1])
        else:
            a_ = var.lo if (var is not None and var.lo is not None) else None
            b_ = var.hi if (var is not None and var.hi is not None) else None
        v0 = base[name]
        islog = bool(var.log) if var is not None else True
        if v0 <= 0:
            islog = False
        if a_ is None or b_ is None:
            defaults.append(name)
            if islog:
                a_ = v0 / 5.0 if a_ is None else a_
                b_ = v0 * 5.0 if b_ is None else b_
            else:
                a_ = v0 - 0.25 * max(abs(v0), 1e-3) if a_ is None else a_
                b_ = v0 + 0.25 * max(abs(v0), 1e-3) if b_ is None else b_
        if not (b_ > a_):
            raise ValueError(f"变量 {name!r} 的范围 ({a_}, {b_}) 无效")
        if not (a_ <= v0 <= b_):
            raise ValueError(f"变量 {name!r} 的当前值 {v0:g} 不在范围 [{a_:g}, {b_:g}] 内")
        lo[j], hi[j], log[j] = a_, b_, islog
    cons = {"margin_min_mv": 50.0, "stable": True, "w_margin": 3.0, "w_stable": 2.0, "w_dc": 10.0, "slack": 0.03, "reg": 0.03}
    cons.update(constraints or {})
    labels = list(g) + ["饱和余量 ≥ %.0f mV" % cons["margin_min_mv"]] + (["闭环稳定"] if cons.get("stable", True) else []) + ["直流收敛"]
    src_vars = {nl.canon(v) for pe in nl.elems if pe.kind == "V" for v in nl.depends(pe.name)}
    bias_bounds = {name: (float(lo[j]), float(hi[j])) for j, name in enumerate(names) if not log[j] and name in src_vars}
    return Problem(nl=nl, process=process, names=names, lo=lo, hi=hi, log=log, default_bounds=defaults, goals=g, cons=cons,
                   base=base, labels=labels, bias_bounds=bias_bounds)


# ---------------------------------------------------------------- 残差
def _slack(name: str, v: float, g: dict) -> float:
    """目标的相对余量：超过要求多少（≥ 类为正表示富余，≤ 类为正表示还没到上限）。"""
    scale = 10.0 if name.endswith(("_db", "_deg", "_pct")) else max(abs(g["value"]), 1e-12)
    if g["op"] == "range":
        return min(v - g["lo"], g["hi"] - v) / scale
    if g["op"] == "min":
        return (v - g["value"]) / scale
    if g["op"] == "max":
        return (g["value"] - v) / scale
    return -abs(v - g["value"]) / scale


def residual(pr: Problem, r: MT.Analysis):
    """残差向量 = [硬约束 …, 软偏好 …]，以及各分量的 (数值, 达成?)。

    硬约束（必须满足）：目标差距、饱和余量、闭环稳定、直流收敛。直流不收敛时其余分量算不了，给一个大的常数。
    软偏好（``cons["slack"]``、``cons["reg"]``，权重很小，可以设成 0）：目标都是单边的时候，达标的点有一片，
    残差都一样是 0——用软项在这一片里挑：各目标的相对余量越均衡越大越好（有界，不会为了余量无限推），
    变量离起点越近越好（不会无端把尺寸改得面目全非）。
    """
    cons, m = pr.cons, r.metrics
    nh = pr.n_hard
    if not r.ok:
        res = np.zeros(nh + pr.n_soft)
        res[:nh] = cons["w_dc"]
        return res, {lab: (None, False) for lab in pr.labels}
    hard, soft, info = [], [], {}
    ws = float(cons.get("slack", 0.0))
    for name, g in pr.goals.items():
        v = MT.metric_in(m, name)
        ok, x = MT.goal_residual(name, v, g["op"], MT.goal_target(g))
        hard.append(g["weight"] * x)
        info[name] = (v, ok)
        if ws > 0:
            soft.append(ws * g["weight"] / (1.0 + 10.0 * max(_slack(name, v, g), 0.0)) if v is not None and math.isfinite(v) else ws * g["weight"])
    req = float(cons["margin_min_mv"])
    _, wm = MT.device_status(pr.ref, r.devices) if pr.ref else ("", (m.get("margin_min_mv") or 0.0) * 1e-3)
    marg = wm * 1e3 if math.isfinite(wm) else -1e3
    x = max(0.0, req - marg) / req
    hard.append(cons["w_margin"] * x)
    if ws > 0:
        soft.append(ws / (1.0 + 10.0 * min(max((marg - req) / (2.0 * req), 0.0), 1.0)))
    info[pr.labels[len(pr.goals)]] = (marg if math.isfinite(marg) else None, x <= 0.0)
    k = len(pr.goals) + 1
    if cons.get("stable", True):
        stable = m.get("cl_stable") != 0.0
        n_rh = len(r.closed.get("rh_poles_hz", [])) if r.closed else 0
        hard.append(cons["w_stable"] * (0.0 if stable else 1.0 + 0.5 * n_rh))
        info[pr.labels[k]] = (bool(stable), bool(stable))
        k += 1
    hard.append(0.0)
    info[pr.labels[k]] = (True, True)
    reg = float(cons.get("reg", 0.0))
    if reg > 0:
        for j, name in enumerate(pr.names):
            v = r.values.get(name, pr.base[name])
            d = math.log(max(v, 1e-300) / pr.base[name]) if pr.log[j] else (v - pr.base[name]) / (pr.hi[j] - pr.lo[j])
            soft.append(reg * d)
    return np.array(hard + soft, dtype=float), info


def infeasible_reason(r: MT.Analysis, ref: dict) -> str:
    """不可行的原因：直流不收敛 / 标称设计里导通的管子截止或退出饱和 / 闭环不稳定。可行返回空串。"""
    if not r.ok:
        return "直流不收敛"
    if ref:
        why, _ = MT.device_status(ref, r.devices)
        if why:
            return why
    if r.closed and r.closed.get("stable") is False:
        return "闭环不稳定"
    return ""


# ---------------------------------------------------------------- 采样
def latin_hypercube(n_pts: int, n_dim: int, rng: np.random.Generator) -> np.ndarray:
    u = np.empty((n_pts, n_dim))
    for j in range(n_dim):
        perm = rng.permutation(n_pts)
        u[:, j] = (perm + rng.random(n_pts)) / n_pts
    return u


# ---------------------------------------------------------------- 结果
@dataclass
class OptResult:
    values: dict                          # 最优的可调变量值
    all_values: dict                      # 全部参数
    result: MT.Analysis                   # 最优点上的完整分析（含曲线）
    residual: float                       # Σ|硬约束残差|：0 表示目标和隐含约束全部满足
    cost: float                           # ½ Σ r²（含软偏好）
    cost_hard: float                      # ½ Σ 硬约束 r²
    achieved: bool                        # 用户目标全部达成
    unmet: list
    active_bounds: list
    trace: list
    scan: list
    seeds: list
    scan_stats: dict
    messages: list
    elapsed: float
    problem: Problem

    def to_dict(self, include_scan: bool = True) -> dict:
        d = {"values": dict(self.values), "all_values": dict(self.all_values), "residual": self.residual, "cost": self.cost,
             "cost_hard": self.cost_hard,
             "achieved": self.achieved, "unmet": list(self.unmet), "active_bounds": list(self.active_bounds),
             "trace": [dict(t) for t in self.trace], "seeds": [dict(s) for s in self.seeds], "scan_stats": dict(self.scan_stats),
             "messages": list(self.messages), "elapsed": self.elapsed,
             "bounds": self.problem.bounds_text(), "analysis": self.result.to_dict()}
        if include_scan:
            d["scan"] = [dict(p) for p in self.scan]
        return MT._jsonable(d)

    def text(self, trace_rows: int = 12) -> str:
        L = []
        head = f"优化完成（{self.elapsed:.1f} s）：全部目标达成" if self.achieved else f"优化结束（{self.elapsed:.1f} s）：有目标没达成"
        L.append(head + f"，硬约束残差 {self.residual:.3g}，目标函数 {self.cost:.3g}（含软偏好）")
        ch = ", ".join(f"{n} {eng(self.problem.base[n])} → {eng(self.values[n])}" for n in self.problem.names
                       if abs(self.values[n] - self.problem.base[n]) > 1e-9 * abs(self.problem.base[n]))
        L.append("  变量：" + (ch or "（变量没有变化）"))
        L.append("  " + self.result.summary().split("\n", 1)[1].replace("\n", "\n  "))
        if self.unmet:
            L.append("  未达成：" + "；".join(self.unmet))
        if self.active_bounds:
            L.append("  顶在边界上（放宽这些范围可能继续改善）：" + "；".join(self.active_bounds))
        if self.messages:
            L.extend("  · " + m for m in self.messages)
        st = self.scan_stats
        if st:
            L.append(f"  粗扫描：{st.get('n')} 点，可行 {st.get('feasible')} 点" + (f"（其中偏置自愈救回 {st['repaired']} 点）" if st.get("repaired") else "")
                     + ("；不可行原因：" + "，".join(f"{k} {v} 点" for k, v in st["reasons"].items()) if st.get("reasons") else ""))
            for h in st.get("hints", []):
                L.append("  · " + h)
        if len(self.trace) > 1:
            L.append(f"  迭代轨迹（起点 #{self.trace[0].get('seed', 0)}，{len(self.trace) - 1} 步，残差 {self.trace[0]['F']:.3g} → {self.trace[-1]['F']:.3g}）：")
            idx = sorted(set(np.linspace(0, len(self.trace) - 1, min(trace_rows, len(self.trace))).round().astype(int).tolist()
                             + list(range(len(self.trace)))[-3:]))
            for i in idx:
                t = self.trace[i]
                ms = "，".join(f"{k} {MT._fmt(k, v)}" for k, v in t["metrics"].items() if v is not None)
                L.append(f"     {t['it']:>3}: F={t['F']:.3g}  {ms}" + (f"   ← {t['note']}" if t.get("note") else ""))
        return "\n".join(L)


# ---------------------------------------------------------------- 主流程
class OptimizationCancelled(RuntimeError):
    """A live session changed settings at a safe checkpoint."""


def optimize(nl, *, goals=None, variables=None, bounds=None, constraints=None, n_scan: int = 300, n_seeds: int = 3,
             min_sep: float = 0.35, max_iter: int = 40, h: float = 0.02, tol: float = 2e-3, process=None, seed: int = 0,
             base=None, time_budget: float = 180.0, on_progress=None, final_full: bool = True, repair: bool = True,
             on_event=None, should_cancel=None, search="lhs") -> OptResult:
    """粗扫描 + LM 迭代。``on_progress(阶段, 已完成, 总数, 说明)`` 用来回报进度。"""
    if search not in ("lhs","de"):
        raise ValueError("search 应为 lhs 或 de")
    if search == "de" and n_scan < 10:
        raise ValueError("差分进化至少需要 10 次扫描")
    t0 = time.time()
    pr = build_problem(nl, process, goals=goals, variables=variables, bounds=bounds, constraints=constraints, base=base)
    n = len(pr.names)
    rng = np.random.default_rng(seed)
    stems = {(MT.split_metric(k) or (k,))[0] for k in pr.goals}
    # 目标里要是有阶跃 / 噪声 / 摆幅类的指标，粗扫描和迭代时也得算它们（否则永远是“没达成”）
    kw = dict(fast=True, curves=False,
              step=bool(stems & {"cl_rise", "cl_overshoot", "cl_settle", "cl_ring"}),
              noise=any(s.startswith(("noise", "en", "flicker")) for s in stems),
              swing=bool(stems & {"swing", "vout_lo", "vout_hi", "icmr_lo", "icmr_hi"}))
    trace_metrics = list(pr.goals) + ["margin_min_mv"]

    def check_cancel():
        if should_cancel and should_cancel():
            raise OptimizationCancelled("设置已修改或用户暂停")

    def event(stage, point):
        if on_event:
            on_event(stage, point)

    def measure(r, u, F):
        return {"values": pr.values(u, full=True), "F": float(F), "ok": bool(r.ok),
                "metrics": {k: MT.metric_in(r.metrics, k) if r.ok else None for k in trace_metrics}}

    def evaluate(u):
        check_cancel()
        r = MT.analyze(nl, pr.values(u, full=True), pr.process, **kw)
        return r, residual(pr, r)[0]

    def on(stage, i, total, msg):
        if on_progress:
            on_progress(stage, i, total, msg)

    # ---- 0. 标称点：记下哪些管子导通（它们在所有设计点上都必须仍导通）
    u_nom = pr.u(pr.base)
    r_nom, res_nom = evaluate(u_nom)
    pr.ref = {d["name"].lower(): d["id"] for d in r_nom.devices if d["id"] > 1e-9}
    event("baseline", {**measure(r_nom, u_nom, 0.5 * float(res_nom @ res_nom)), "feasible": not infeasible_reason(r_nom, pr.ref), "note": "标称点分析"})

    # ---- 1. 粗扫描（+ 偏置自愈）
    # The same bounded simulator, bias repair and cancellation checkpoints
    # serve both global strategies. A scan never displaces the nominal seed.
    scan, n_rep, n_feasible = [], 0, 0
    deadline = t0 + time_budget * 0.5
    limit = max(int(n_scan), 1) + 1

    class ScanComplete(Exception):
        pass

    def sample(u):
        nonlocal n_rep, n_feasible
        i = len(scan)
        if i and (i >= limit or time.time() > deadline):
            raise ScanComplete
        r, res = evaluate(u)
        if not pr.ref and r.ok:
            pr.ref = {d["name"].lower(): d["id"] for d in r.devices if d["id"] > 1e-9}
        reason = infeasible_reason(r, pr.ref)
        repaired = ""
        if reason and repair and pr.bias_bounds and r.ok:
            m_before = MT.device_status(pr.ref, r.devices)[1]
            rep = B.repair_bias(nl, pr.values(u, full=True), pr.process, pr.bias_bounds, d0=r.dc, ref=pr.ref)
            if rep["changed"] and rep["margin"] > m_before + 1e-6:
                u_try = pr.u(rep["values"])
                r2, res2 = evaluate(u_try)
                if MT.device_status(pr.ref, r2.devices)[1] > m_before + 1e-6:
                    u, r, res = u_try, r2, res2
                    reason = infeasible_reason(r, pr.ref)
                    if not reason:
                        n_rep += 1
                    repaired = "，".join(f"{k} {eng(a)}→{eng(b)}" for k, (a, b) in rep["changed"].items())
        scan.append({"i": i, "u": u.tolist(), "values": pr.values(u), "F": 0.5 * float(res @ res), "ok": r.ok, "feasible": not reason,
                     "reason": reason, "repaired": repaired, "message": r.message,
                     "metrics": {k: (float(v) if r.ok and (v := MT.metric_in(r.metrics, k)) is not None else None)
                                 for k in trace_metrics}})
        n_feasible += int(not reason)
        event("scan", {**scan[-1], "values": pr.values(u, full=True), "completed": i + 1, "total": limit, "feasible_count": n_feasible})
        if i % 25 == 0 or i == limit - 1:
            on("粗扫描", i + 1, limit, f"{sum(p['feasible'] for p in scan)} 点可行")
        # Keep electrically invalid samples out of the winning population.
        cost = scan[-1]["F"]
        return (cost / (1.0 + cost) if math.isfinite(cost) else 1.0) + bool(reason)

    try:
        sample(u_nom)
        if search == "de":
            from scipy.optimize import differential_evolution
            size = max(5, min(4 * max(n, 2), int(n_scan) // 2))
            population = latin_hypercube(size, n, rng)
            population[0] = u_nom
            differential_evolution(sample, [(0.0, 1.0)] * n, init=population,
                                   seed=seed, maxiter=math.ceil(n_scan / size) - 1,
                                   polish=False, tol=0, atol=0, workers=1)
        else:
            for u in latin_hypercube(limit - 1, n, rng):
                sample(u)
    except ScanComplete:
        pass
    stop_scan = len(scan)
    feas = [p for p in scan if p["feasible"]]
    bad_u = np.array([p["u"] for p in scan if not p["feasible"]])
    good_u = np.array([p["u"] for p in scan if p["feasible"]])
    hints = []
    if len(bad_u) and len(good_u):
        for j, name in enumerate(pr.names):
            mb, mg = bad_u[:, j].mean(), good_u[:, j].mean()
            if abs(mb - mg) > 0.18:
                hints.append(f"不可行点的 {name} 平均落在范围的 {mb:.0%} 处（可行点 {mg:.0%}）：往{'低' if mb > mg else '高'}的一侧容易出问题")
    stats = {"search":search, "n": len(scan), "feasible": len(feas), "repaired": n_rep,
             "reasons": dict(Counter(p["reason"] for p in scan if not p["feasible"])), "hints": hints}
    messages = []
    if stop_scan < limit and time.time() > deadline:
        messages.append(f"粗扫描用了 {time_budget * 0.5:.0f} s 只跑完 {stop_scan}/{limit} 点（可加大 time_budget 或减小 n_scan）")
    if n_rep:
        messages.append(f"偏置自愈：{n_rep} 个点尺寸变了以后偏置电压不再合适，已把电压型偏置调到可行平台的中点")

    # ---- 2. 选起点
    seeds = []
    for p in sorted(feas, key=lambda p: p["F"]):
        if all(np.linalg.norm(np.array(p["u"]) - np.array(q["u"])) >= min_sep for q in seeds):
            seeds.append(p)
        if len(seeds) >= n_seeds:
            break
    if not feas:
        messages.append("粗扫描没有找到可行点：从目标函数最小的不可行点出发尝试，结果仅供参考——先核对偏置是否自洽、变量范围是否合理")
        seeds = sorted(scan, key=lambda p: p["F"])[:n_seeds]

    # ---- 3. LM
    best, best_trace = (np.array(seeds[0]["u"]), seeds[0]["F"]), []
    for si, sd in enumerate(seeds):
        if time.time() - t0 > time_budget:
            messages.append(f"到达时间预算（{time_budget:.0f} s），第 {si + 1} 个起点没有跑")
            break
        event("seed", {"seed": si, "total": len(seeds), "note": f"选择起点 {si + 1}"})
        u_fin, F_fin, trace = _lm(evaluate, pr, np.array(sd["u"]), max_iter, h, tol, t0 + time_budget,
                                  on_event=lambda stage, point: event(stage, {**point, "seed": si}))
        for t in trace:
            t["seed"] = si
        if best is None or F_fin < best[1]:
            best, best_trace = (u_fin.copy(), F_fin), trace
        on("迭代", si + 1, len(seeds), f"起点 {si + 1}：残差 {sd['F']:.3g} → {F_fin:.3g}")
    u_best = best[0]

    # ---- 4. 完整分析与报告
    check_cancel()
    vals = pr.values(u_best, full=True)
    event("verify", {"note": "完整分析最终候选点"})
    if final_full:
        r_fin = MT.analyze(nl, vals, pr.process)
    else:
        r_fin = evaluate(u_best)[0]
    check_cancel()
    res_fin, info = residual(pr, r_fin)
    r_fin.goals, r_fin.residual = MT._goals(r_fin.metrics, pr.goals, r_fin)   # 报告的目标表 = 网表目标 + 调用时给的目标
    hard = res_fin[:pr.n_hard]
    unmet = []
    for name, g in pr.goals.items():
        v, ok = info.get(name, (None, False))
        if not ok:
            unmet.append(f"{name} {MT._fmt(name, v)} {MT.goal_text(name, g)}")
    reason = infeasible_reason(r_fin, pr.ref)
    if reason:
        unmet.append("最终工作点不可行：" + reason)
    active = []
    for j, name in enumerate(pr.names):
        if u_best[j] <= 0.01:
            active.append(f"{name} 在下限 {eng(pr.lo[j])}")
        elif u_best[j] >= 0.99:
            active.append(f"{name} 在上限 {eng(pr.hi[j])}")
    return OptResult(values=pr.values(u_best), all_values=vals, result=r_fin, residual=float(np.sum(np.abs(hard))),
                     cost=0.5 * float(res_fin @ res_fin), cost_hard=0.5 * float(hard @ hard), achieved=not unmet,
                     unmet=unmet, active_bounds=active,
                     trace=best_trace, scan=scan, seeds=[{"i": s["i"], "F": s["F"], "values": s["values"], "feasible": s["feasible"]} for s in seeds],
                     scan_stats=stats, messages=messages, elapsed=time.time() - t0, problem=pr)


# ---------------------------------------------------------------- LM
def _bad_step(prev: MT.Analysis, new: MT.Analysis, cons: dict, ref: dict | None = None) -> str:
    """步子走坏的原因：直流变不收敛，或有原本饱和的管子掉出饱和 / 截止。返回空串表示没问题。"""
    if not new.ok:
        return "直流不收敛" if prev.ok else ""
    if ref:
        p_why, _ = MT.device_status(ref, prev.devices)
        n_why, _ = MT.device_status(ref, new.devices)
        if n_why and not p_why:
            return n_why.replace("退出饱和", "饱和→线性")
    was = {d["name"]: d for d in prev.devices}
    lost = [f"{d['name']} 饱和→{'线性' if d['region'] == 'triode' else d['region']}" for d in new.devices
            if d["name"] in was and was[d["name"]]["region"] == "saturation" and was[d["name"]]["id"] > 1e-9 and d["region"] != "saturation"]
    if lost:
        return "、".join(lost)
    if cons.get("stable", True) and prev.closed and prev.closed.get("stable") and new.closed and not new.closed.get("stable"):
        return "闭环出现右半平面极点"
    return ""


def _lm(evaluate, pr: Problem, u0: np.ndarray, max_iter: int, h: float, tol: float, deadline: float, on_event=None):
    n = len(u0)
    u = np.clip(u0, 0.0, 1.0)
    r_a, res = evaluate(u)                       # r_a: 标称Analysis，res: 残差向量
    F = 0.5 * float(res @ res)
    lam = 1e-2

    def rec(it, F_, note=""):
        return {"it": it, "F": F_, "values": pr.values(u), "lam": lam, "note": note,
                "metrics": {k: (float(v) if (v := MT.metric_in(r_a.metrics, k)) is not None else None)
                            for k in list(pr.goals) + ["margin_min_mv"]}}

    trace = [rec(0, F)]
    if on_event:
        on_event("lm", {**trace[0], "values": pr.values(u, full=True), "accepted": True, "ok": bool(r_a.ok), "feasible": not infeasible_reason(r_a, pr.ref)})
    for it in range(1, max_iter + 1):
        if time.time() > deadline:
            trace[-1]["note"] = "到达时间预算"
            break
        # ---- Jacobian（前进差分；差分点越界就换方向，两侧都越界则这一列记零）
        J = np.zeros((len(res), n))
        for j in range(n):
            du = np.zeros(n)
            du[j] = h if u[j] + h <= 1.0 else -h
            up = np.clip(u + du, 0.0, 1.0)
            rp, resp = evaluate(up)
            if _bad_step(r_a, rp, pr.cons, pr.ref):
                du[j] = -du[j]
                up = np.clip(u + du, 0.0, 1.0)
                rp, resp = evaluate(up)
                if _bad_step(r_a, rp, pr.cons, pr.ref):
                    continue
            J[:, j] = (resp - res) / du[j]
        A = J.T @ J
        g = J.T @ res
        if np.linalg.norm(g) < 1e-10 or not np.all(np.isfinite(J)):
            break
        accepted, note, step_norm = False, "", 0.0
        lam_try = lam
        for _ in range(16):
            try:
                d = np.linalg.solve(A + lam_try * np.diag(np.diag(A) + 1e-10), -g)
            except np.linalg.LinAlgError:
                lam_try *= 10.0
                continue
            scale, bad, r_new, res_new = 1.0, "", None, None
            for _try in range(6):                              # 区域变化：沿同一方向缩步
                u_new = np.clip(u + scale * d, 0.0, 1.0)
                r_new, res_new = evaluate(u_new)
                bad = _bad_step(r_a, r_new, pr.cons, pr.ref)
                if not bad:
                    break
                scale *= 0.5
            F_new = 0.5 * float(res_new @ res_new)
            if not bad and F_new < F:
                if scale < 1.0:
                    note = f"缩步 ×{scale:.3g} 避开 {bad}" if bad else f"缩步 ×{scale:.3g}"
                step_norm = float(np.linalg.norm(u_new - u))
                u, res, F, r_a = u_new, res_new, F_new, r_new
                lam = max(lam_try / 3.0, 1e-9)
                accepted = True
                break
            lam_try *= 4.0
            if lam_try > 1e10:
                note = f"步子被拒（{bad or '目标函数上升'}）"
                break
        if not accepted:
            if on_event:
                on_event("rejected", {**rec(it, F, note or "未接受试探步"), "values": pr.values(u, full=True), "accepted": False, "ok": bool(r_a.ok)})
            if note:
                trace[-1]["note"] = (trace[-1]["note"] + "；" if trace[-1]["note"] else "") + note
            break
        trace.append(rec(it, F, note))
        if on_event:
            on_event("lm", {**trace[-1], "values": pr.values(u, full=True), "accepted": True, "ok": bool(r_a.ok), "feasible": not infeasible_reason(r_a, pr.ref)})
        if step_norm < tol or (trace[-2]["F"] - F) < 1e-6 * max(F, 1e-12):
            break
    return u, F, trace
