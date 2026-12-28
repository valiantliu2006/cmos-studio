"""直流工作点：牛顿法 + gmin 步进 + 源步进，外加理想共模反馈（.cmfb）。

未知量向量 x = [节点电压 …, 支路电流 …, 强制节点支路 …, 共模反馈 drive 值 …]。
支路电流属于：电压源、R = 0 的电阻、电感（直流短路）、E/H 受控源。电压源的支路电流以
“从正端经源内部流到负端”为正。

每个元件先算残差（节点 KCL 之和、支路方程），再按同一套下标写入 Jacobian，
所以牛顿法用的导数与小信号矩阵用的电导是同一组数。

理想共模反馈：drive 源的值是未知量，约束是 sense 节点 = target，和电路方程一起用牛顿法解。
输出共模对偏置极其敏感，所以用“目标延拓”：先在网表偏置下解出自然共模，再把目标分几步推过去。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import mosfet as MF
from .netlist import Circuit, GROUND
from .process import Process

VTOL = 1e-9          # 节点电压收敛判据（V）
ITOL = 1e-15         # 支路电流收敛判据（A）
RTOL = 1e-10         # 残差收敛判据（A）
GMIN_FINAL = 1e-12


@dataclass
class DCResult:
    circ: Circuit
    x: np.ndarray
    converged: bool
    iterations: int
    method: str
    gmin: float
    ops: list = field(default_factory=list)
    branch_i: dict = field(default_factory=dict)
    power: dict = field(default_factory=dict)
    residual: dict = field(default_factory=dict)
    cmfb: list = field(default_factory=list)
    overrides: dict = field(default_factory=dict)
    message: str = ""
    sys: object = None

    def v(self, node: str) -> float:
        i = self.circ.idx(node)
        return 0.0 if i is None else float(self.x[i])

    def op(self, name: str) -> MF.MosOp:
        return next(o for o in self.ops if o.name.lower() == name.lower())


class DCSystem:
    """把一张数值电路的未知量编号与残差/Jacobian 装配固定下来，反复求解时不必重建。"""

    def __init__(self, circ: Circuit, process: Process, force: dict | None = None, cmfb: bool = False):
        self.circ = circ
        self.process = process
        self.temp_c = float(circ.options.get("temp", process.temp_c))
        self.force = dict(force or {})
        self.branch: dict[str, int] = {}
        k = circ.n
        for e in circ.elems:
            if e.kind in ("V", "L", "E", "H") or (e.kind == "R" and e.value == 0):
                self.branch[e.name.lower()] = k
                k += 1
        self.forced_idx: dict[str, int] = {}
        for node in self.force:
            self.forced_idx[node] = k
            k += 1
        self.drives: dict[str, int] = {}                   # drive 源名 → 未知量下标
        self.sense: list[list] = []                        # [方程行, sense 节点, target, drive 未知量]
        self.cmfb = cmfb and bool(circ.cmfb)
        for cf in (circ.cmfb if self.cmfb else []):
            drive, sense, target = cf["drive"].lower(), cf["sense"], float(cf.get("target", 0.0))
            if drive not in self.branch or circ.idx(sense) is None:
                raise ValueError(f".cmfb 的 drive={drive!r} 必须是电压源，sense={sense!r} 必须是节点")
            if drive not in self.drives:
                self.drives[drive] = k
                k += 1
            self.sense.append([k, sense, target, self.drives[drive]])
            k += 1
        self.N = k
        self.n_node = circ.n
        self.x0 = np.zeros(self.N)                         # 初值：.ic 给出的节点电压，其余为 0
        for node, val in circ.ic.items():
            i = circ.idx(node)
            if i is not None:
                self.x0[i] = val
        for name, di in self.drives.items():               # drive 的初值取网表里的值
            self.x0[di] = circ.elem(name).dc

    def src_value(self, e, scale: float, overrides: dict, x=None) -> float:
        di = self.drives.get(e.name.lower())
        if di is not None and x is not None:
            return float(x[di])
        ov = overrides.get(e.name.lower())
        return float(ov) if ov is not None else e.dc * scale

    # ------------------------------------------------------------------ 装配
    def assemble(self, x: np.ndarray, gmin: float = GMIN_FINAL, scale: float = 1.0, overrides: dict | None = None):
        circ, idx = self.circ, self.circ.idx
        overrides = overrides or {}
        N = self.N
        r = np.zeros(N)
        J = np.zeros((N, N))

        def v(node: str) -> float:
            i = idx(node)
            return 0.0 if i is None else x[i]

        def branch(br: int, a: str, b: str, resid: float) -> None:
            """写支路方程残差 resid，并把支路电流写进两端的 KCL。"""
            r[br] += resid
            for ii, s in ((idx(a), 1.0), (idx(b), -1.0)):
                if ii is not None:
                    J[br, ii] += s
                    J[ii, br] += s
                    r[ii] += s * x[br]

        for i in range(circ.n):                             # 每个节点对地 gmin：避免矩阵奇异
            r[i] += gmin * x[i]
            J[i, i] += gmin

        # ---- MOS ----
        for m in circ.moses:
            op = MF.operate(self.process.model(m.type).at(m.l), m.type, m.w, m.l, v(m.d), v(m.g), v(m.s), v(m.b), m.nf, m.m,
                            m.ad, m.as_, m.pd, m.ps, self.temp_c, caps=False)
            ids, (jg, jd, js, jb) = op.id_signed, op.jac
            for node, sign in ((m.d, 1.0), (m.s, -1.0)):
                ri = idx(node)
                if ri is None:
                    continue
                r[ri] += sign * ids
                for cn, val in ((m.g, jg), (m.d, jd), (m.s, js), (m.b, jb)):
                    ci = idx(cn)
                    if ci is not None:
                        J[ri, ci] += sign * val

        # ---- 其它元件 ----
        for e in circ.elems:
            k = e.kind
            a, b = (e.nodes + ["0", "0"])[:2]
            ia, ib = idx(a), idx(b)
            br = self.branch.get(e.name.lower())
            if k == "R" and e.value > 0:
                g = 1.0 / e.value
                if ia is not None:
                    r[ia] += g * (v(a) - v(b))
                    J[ia, ia] += g
                    if ib is not None:
                        J[ia, ib] -= g
                if ib is not None:
                    r[ib] += g * (v(b) - v(a))
                    J[ib, ib] += g
                    if ia is not None:
                        J[ib, ia] -= g
            elif k == "R" or k == "L":                      # R = 0 或电感：直流短路
                branch(br, a, b, v(a) - v(b))
            elif k == "V":
                di = self.drives.get(e.name.lower())
                if di is not None:                          # 共模反馈驱动的源：值是未知量
                    branch(br, a, b, v(a) - v(b) - x[di])
                    J[br, di] -= 1.0
                else:
                    branch(br, a, b, v(a) - v(b) - self.src_value(e, scale, overrides))
            elif k == "I":
                cur = self.src_value(e, scale, overrides)
                if ia is not None:
                    r[ia] += cur
                if ib is not None:
                    r[ib] -= cur
            elif k == "G":                                  # 压控电流源 i(a→b) = gain·(vc − vd)
                ic, id_ = idx(e.nodes[2]), idx(e.nodes[3])
                cur = e.gain * (v(e.nodes[2]) - v(e.nodes[3]))
                for ii, s in ((ia, 1.0), (ib, -1.0)):
                    if ii is not None:
                        r[ii] += s * cur
                        if ic is not None:
                            J[ii, ic] += s * e.gain
                        if id_ is not None:
                            J[ii, id_] -= s * e.gain
            elif k == "E":                                  # 压控电压源 v(a) − v(b) = gain·(vc − vd)
                c, d = e.nodes[2], e.nodes[3]
                branch(br, a, b, v(a) - v(b) - e.gain * (v(c) - v(d)))
                for ii, s in ((idx(c), -e.gain), (idx(d), e.gain)):
                    if ii is not None:
                        J[br, ii] += s
            elif k in ("F", "H"):
                bv = self.branch.get(str(e.vname).lower())
                if bv is None:
                    raise ValueError(f"{e.name}: 控制源 {e.vname!r} 不是电压源")
                if k == "F":                                # 流控电流源 i(a→b) = gain·i(vname)
                    cur = e.gain * x[bv]
                    if ia is not None:
                        r[ia] += cur
                        J[ia, bv] += e.gain
                    if ib is not None:
                        r[ib] -= cur
                        J[ib, bv] -= e.gain
                else:                                       # 流控电压源 v(a) − v(b) = gain·i(vname)
                    branch(br, a, b, v(a) - v(b) - e.gain * x[bv])
                    J[br, bv] -= e.gain

        # ---- 共模反馈：v(sense) = target ----
        for row, node, target, di in self.sense:
            r[row] += x[idx(node)] - target
            J[row, idx(node)] += 1.0

        # ---- 强制节点 ----
        for node, fi in self.forced_idx.items():
            i = idx(node)
            r[fi] += x[i] - self.force[node]
            J[fi, i] += 1.0
            J[i, fi] += 1.0
            r[i] += x[fi]
        return r, J

    # ------------------------------------------------------------------ 牛顿
    def newton(self, x0, gmin: float = GMIN_FINAL, scale: float = 1.0, overrides=None, maxit: int = 150, vtol: float = VTOL):
        """阻尼牛顿。线搜索以残差 2-范数为准则（牛顿方向是它的下降方向），步长很小时直接接受。
        ``vtol`` 是节点电压的收敛步长；只需要粗略解时（比如找偏置窗口）可以放宽。"""
        x = np.array(x0, dtype=float)
        n = self.n_node
        r, J = self.assemble(x, gmin, scale, overrides)
        nrm = float(np.linalg.norm(r)) if np.all(np.isfinite(r)) else float("inf")
        for it in range(1, maxit + 1):
            if not np.isfinite(nrm):
                return x, False, it, nrm
            try:
                dx = np.linalg.solve(J, -r)
            except np.linalg.LinAlgError:
                dx = np.linalg.lstsq(J, -r, rcond=None)[0]
            if not np.all(np.isfinite(dx)):
                return x, False, it, nrm
            alpha = 1.0
            big = float(np.max(np.abs(dx[:n]))) if n else 0.0
            if big > 1.0:                                   # 节点电压一步最多改 1 V
                alpha = 1.0 / big
            if self.drives:                                 # 共模反馈 drive 一步最多改 0.2 V
                bd = float(np.max(np.abs(dx[list(self.drives.values())])))
                if bd * alpha > 0.2:
                    alpha = 0.2 / bd
            accepted = False
            for _ in range(18):
                xn = x + alpha * dx
                rn, Jn = self.assemble(xn, gmin, scale, overrides)
                if np.all(np.isfinite(rn)):
                    nn = float(np.linalg.norm(rn))
                    if nn <= nrm or alpha < 0.02:
                        x, r, J, nrm = xn, rn, Jn, nn
                        accepted = True
                        break
                alpha *= 0.5
            if not accepted:
                return x, False, it, nrm
            step = float(np.max(np.abs(alpha * dx[:n]))) if n else 0.0
            stepi = float(np.max(np.abs(alpha * dx[n:]))) if self.N > n else 0.0
            if step < vtol and stepi < ITOL and nrm < RTOL * max(1.0, self.N):
                return x, True, it, nrm
        return x, False, maxit, nrm

    def solve(self, x0=None, overrides=None, maxit: int = 150):
        """依次尝试：直接牛顿 → gmin 步进 → 源步进。返回 (x, 收敛, 迭代数, 方法, gmin)。"""
        overrides = overrides or {}
        x0 = self.x0 if x0 is None else np.asarray(x0, dtype=float)
        x, ok, it, _ = self.newton(x0, GMIN_FINAL, 1.0, overrides, maxit)
        if ok:
            return x, True, it, "direct", GMIN_FINAL
        xg, g, it = x0.copy(), 1e-1, it
        while True:                                         # gmin：0.1 S → 1 pS，每十倍一步
            xg, ok, it, _ = self.newton(xg, g, 1.0, overrides, maxit)
            if not ok:
                break
            if g <= GMIN_FINAL:
                return xg, True, it, "gmin", GMIN_FINAL
            g = max(GMIN_FINAL, g / 10.0)
        xs, s = self.x0.copy(), 0.05
        while True:                                         # 源步进：独立源从 5% 爬到 100%
            g = 1e-3 if s < 1.0 else GMIN_FINAL
            xs, ok, it, _ = self.newton(xs, g, s, overrides, maxit)
            if not ok:
                break
            if s >= 1.0:
                return xs, True, it, "source", GMIN_FINAL
            s = min(1.0, s * 1.5)
        return xs, False, it, "failed", GMIN_FINAL


def _power(sys_: DCSystem, x: np.ndarray, overrides: dict) -> tuple[dict, float]:
    """每个独立源输出的功率（正 = 向电路供电）与总功耗（只累计供电的源）。"""
    circ, out = sys_.circ, {}
    for e in circ.elems:
        if e.kind == "V":
            val = sys_.src_value(e, 1.0, overrides, x)
            i = float(x[sys_.branch[e.name.lower()]])
            out[e.name] = {"kind": "V", "voltage": val, "current_out": -i, "power": -val * i}
        elif e.kind == "I":
            val = sys_.src_value(e, 1.0, overrides, x)
            va = 0.0 if circ.idx(e.nodes[0]) is None else float(x[circ.idx(e.nodes[0])])
            vb = 0.0 if circ.idx(e.nodes[1]) is None else float(x[circ.idx(e.nodes[1])])
            out[e.name] = {"kind": "I", "current": val, "power": val * (vb - va)}
    return out, sum(max(d["power"], 0.0) for d in out.values())


def operating_points(sys_: DCSystem, x: np.ndarray, caps: bool = True) -> list:
    """各管子的工作点。``caps=False`` 只算电流、跨导、区域（只要判断饱和与否时更快）。"""
    circ, proc, ops = sys_.circ, sys_.process, []
    for m in circ.moses:
        g = lambda node: 0.0 if circ.idx(node) is None else float(x[circ.idx(node)])  # noqa: E731
        op = MF.operate(proc.model(m.type).at(m.l), m.type, m.w, m.l, g(m.d), g(m.g), g(m.s), g(m.b), m.nf, m.m, m.ad, m.as_,
                        m.pd, m.ps, sys_.temp_c, caps=caps)
        op.name = m.name
        ops.append(op)
    return ops


def _drive_name(sys_: DCSystem, di: int) -> str:
    return next(n for n, d in sys_.drives.items() if d == di)


def solve_dc(circ: Circuit, process: Process, x0=None, overrides=None, force=None, do_cmfb=True, maxit=150,
             cmfb_steps: int = 8) -> DCResult:
    """求直流工作点。``overrides`` 临时改独立源的值（不改网表）；``force`` 强制节点电压。

    带共模反馈时用目标延拓：drive 固定在网表值先解一次，得到自然共模；再把 sense 的目标从自然值
    分 ``cmfb_steps`` 步推到要求值，每步用上一步的解热启动。中途解消失就报告最多到得了哪里。
    """
    overrides = dict(overrides or {})
    sys_ = DCSystem(circ, process, force, cmfb=do_cmfb)
    x0 = sys_.x0 if x0 is None else x0
    message, cmfb_log = "", []
    if not sys_.cmfb:
        x, ok, it, method, gmin = sys_.solve(x0, overrides, maxit)
        message = "" if ok else f"直流不收敛（最后用的是 {method}）"
    else:
        base = DCSystem(circ, process, force, cmfb=False)
        xb, ok, it, method, gmin = base.solve(base.x0, overrides, maxit)
        x = sys_.x0.copy()
        if not ok and len(sys_.drives) == 1:
            # 网表给的 drive 值处无解：在它两侧按 0.1 V 步长扫，找一个能收敛的起点
            dname = next(iter(sys_.drives))
            nom = circ.elem(dname).dc
            vmax = max([abs(e.dc) for e in circ.elems if e.kind == "V"] + [1.0]) + 0.5
            for k in range(1, 61):
                for sgn in ((1, -1) if k % 2 else (-1, 1)):
                    g = nom + sgn * 0.1 * ((k + 1) // 2)
                    if g < -0.5 or g > vmax:
                        continue
                    ov = dict(overrides)
                    ov[dname] = g
                    xb, ok, it, method, gmin = base.solve(base.x0, ov, maxit)
                    if ok:
                        overrides[dname] = g
                        break
                if ok:
                    break
        if ok:
            x[: base.N] = xb
            for dname, di in sys_.drives.items():
                x[di] = overrides.get(dname, circ.elem(dname).dc)
            want = [row[2] for row in sys_.sense]
            start = [float(xb[circ.idx(row[1])]) for row in sys_.sense]
            reached = list(start)
            okn = True
            for step in range(1, cmfb_steps + 1):
                for row, s0, s1 in zip(sys_.sense, start, want):
                    row[2] = s0 + (s1 - s0) * step / cmfb_steps
                xn, okn, itn, _ = sys_.newton(x, GMIN_FINAL, 1.0, overrides, maxit)
                it += itn
                if not okn:
                    xn, okn, itn, _, _ = sys_.solve(x, overrides, maxit)
                    it += itn
                if not okn:
                    break
                x = xn
                reached = [float(x[circ.idx(row[1])]) for row in sys_.sense]
            ok = okn
            if not ok:
                fmt = lambda vals: "，".join(f"{row[1]}={v:.3f} V" for row, v in zip(sys_.sense, vals))  # noqa: E731
                message = (f"共模反馈够不到目标（要求 {fmt(want)}）：网表偏置下的自然共模是 {fmt(start)}，"
                           f"最多只能到 {fmt(reached)}，再往前直流解消失——偏置不自洽或电源余量不够")
            for row, s1 in zip(sys_.sense, want):
                row[2] = s1
        else:
            message = "带共模反馈的直流无解：drive 固定在网表值时就不收敛，先检查偏置"
        for row in sys_.sense:
            dname = _drive_name(sys_, row[3])
            cur = float(x[circ.idx(row[1])])
            cmfb_log.append({"sense": row[1], "target": row[2], "reached": cur, "drive": circ.elem(dname).name,
                             "value": float(x[row[3]]), "error": cur - row[2], "converged": ok})
            overrides[dname] = float(x[row[3]])

    r, _ = sys_.assemble(x, GMIN_FINAL, 1.0, overrides)
    res = {node: float(r[i]) for i, node in enumerate(circ.nodes)}
    power, total = _power(sys_, x, overrides)
    out = DCResult(circ=circ, x=x, converged=ok, iterations=it, method=method, gmin=gmin,
                   branch_i={name: float(x[k]) for name, k in sys_.branch.items()},
                   power={"sources": power, "total": total}, residual=res, cmfb=cmfb_log, overrides=overrides,
                   message=message, sys=sys_)
    out.ops = operating_points(sys_, x)
    if not ok:
        worst = sorted(res.items(), key=lambda kv: -abs(kv[1]))[:5]
        vmax = 2.0 * max([abs(e.dc) for e in circ.elems if e.kind == "V"] + [1.0])
        crazy = [n for n in circ.nodes if abs(out.v(n)) > vmax]
        if crazy:
            out.message += f"；节点电压超出电源范围（|V| > {vmax:g} V）：{', '.join(crazy[:6])}"
        out.message += "；KCL 残差最大的节点：" + "，".join(f"{n}({v:.1e} A)" for n, v in worst)
    return out


def dc_transfer(sys_: DCSystem, source: str, values, x0=None, overrides=None):
    """大信号直流传输：扫描一个独立源，逐点用上一点的解热启动。返回 [{value, x, ops, ok}]。"""
    overrides = dict(overrides or {})
    x = sys_.x0 if x0 is None else np.asarray(x0, dtype=float)
    out = []
    for val in values:
        ov = dict(overrides)
        ov[source.lower()] = float(val)
        xn, ok, it, meth, _ = sys_.solve(x, ov)
        if ok:
            x = xn
        out.append({"value": float(val), "x": xn.copy(), "ops": operating_points(sys_, xn), "ok": ok, "method": meth})
    return out


def close_loop(circ: Circuit, process, source: str, beta: float, out: list, steps: int = 8, ref: float = 0.0,
               noninv_v: float | None = None, out_ideal: float | None = None, x_open=None) -> DCResult:
    """把反馈真正接上，解非线性直流：v(反相端) = E + β·v(out)，用压控电压源实现。

    反馈接上以后反相端的直流由输出决定，原来的偏置源要换成参考 E。E 不能随手取原来的偏置值：
    E 若恰好等于同相端电压，则 v⁺ − v⁻ = −β·v(out)，唯一的解就是 v(out) = 0。
    * 给了 ``noninv_v``（同相端的直流电压）：取 E 使闭环输出 = (v⁺ − ref)/β，默认 ref = 0，即输出跟随同相端；
    * 没有同相端（单端反相输入）时给 ``out_ideal``：取 E 使输出停在这个值（比如开环时的输出电压）。
    两种情况都做延拓：第 k 步 β_k = β·k/steps，E_k = E(0) − β_k·v_out,ideal，理想输出一路不变，
    每一步的解都挨着最终解；固定 E 只升 β 的话，中途会把输出推到电源轨上。
    每步用上一步的解热启动，第一步用 ``x_open``（开环直流解，按节点名映射过来）。
    返回的是**原电路**在这个工作点的直流解：反相端源用 ``overrides`` 固定成闭环后的值，
    所以摆幅、共模范围这些要在原电路上强制扫描的分析可以直接接着用；``closed_loop`` 里放 E、理想输出等信息。
    """
    from .netlist import Circuit as C_, Elem
    e = circ.elem(source)
    if e.kind != "V":
        raise ValueError(f"{source!r} 不是电压源，不能这样闭合反馈")
    g = next(n for n in e.nodes if n != GROUND)
    other = e.nodes[1] if e.nodes[0] == g else e.nodes[0]
    n = "__fb_ref"
    beta, steps = float(beta), max(int(steps), 1)
    out = [(o, 1.0) if isinstance(o, str) else o for o in out]   # 节点名或 (节点, 系数) 都行
    e0 = float(e.dc)                                             # β = 0 时反相端的电压
    if noninv_v is not None:
        if beta == 0:
            raise ValueError("求闭环工作点需要非零的 β")
        e0, out_ideal = float(noninv_v), (float(noninv_v) - float(ref)) / beta
    out_ideal = None if out_ideal is None else float(out_ideal)
    elems = [x for x in circ.elems if x.name.lower() != source.lower()]
    elems.append(Elem(kind="V", name="__FBREF", nodes=[n, other], dc=e0))
    elems.append(Elem(kind="E", name="__FB", nodes=[g, n, out[0][0], (out[1][0] if len(out) > 1 else GROUND)], gain=0.0))
    c2 = C_(title=circ.title, moses=circ.moses, elems=elems, nodes=sorted(set(circ.nodes) | {n}), outs=circ.outs,
            inps=circ.inps, cmfb=[dict(c) for c in circ.cmfb], beta=beta, supply=circ.supply, options=circ.options,
            params=circ.params, ic={}, process_name=circ.process_name, tech=circ.tech).finalize()
    vref, fb = c2.elem("__FBREF"), c2.elem("__FB")

    def remap(xo, c_from, c_to, default: float) -> np.ndarray:
        """把一个电路的解按节点名搬到另一个电路（节点数、支路编排不同），支路电流从 0 开始。"""
        xn = np.zeros(DCSystem(c_to, process).N)
        for node, i in c_to._nmap.items():
            j = c_from._nmap.get(node)
            if i is not None:
                xn[i] = default if (xo is None or j is None) else float(xo[j])
        return xn

    x, res, it_all = None, None, 0
    for k in range(1, steps + 1):
        bk = beta * k / steps
        fb.gain = bk
        vref.dc = e0 - bk * out_ideal if out_ideal is not None else float(ref)
        if x is None:
            x = remap(x_open, circ, c2, vref.dc)
        res = solve_dc(c2, process, x0=x)
        x, it_all = res.x, it_all + res.iterations
        if not res.converged:
            res.message = f"反馈延拓在第 {k}/{steps} 步（β = {bk:.3g}）失败：{res.message}"
            return res
    fin = solve_dc(circ, process, x0=remap(res.x, c2, circ, 0.0), overrides={source.lower(): float(res.v(g))})
    if not fin.converged:                                        # 理论上是同一个解，收敛失败就退回闭环电路的解
        fin = res
        fin.message = "闭环工作点已求出，但回到原电路复核时未收敛"
    # Retain the actual feedback circuit for a unity-gain common-mode sweep.
    # A fixed open-loop input offset would otherwise rail a high gain stage.
    if fin is not res and beta == 1 and noninv_v is not None and abs(vref.dc)<1e-12:
        fin.follower = res
    fin.closed_loop = {"beta": beta, "ref": float(vref.dc), "ideal": out_ideal, "v_inv": float(res.v(g)),
                       "steps": steps, "iterations": it_all + fin.iterations}
    return fin
