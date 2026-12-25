"""小信号 MNA：在工作点处线性化，装配实矩阵 G、C，统一方程 (G + sC)·x = b(s)。

线性化之后，R、C、L 统一为复导纳 y = 1/R、sC、1/(sL)；MOS 的 gm、gmb 是受控源，不是阻抗，
会使矩阵不对称。地节点的行列不出现。装配规则：

* 导纳 y 接在 a、b 之间：        Y[a,a] += y，Y[b,b] += y，Y[a,b] -= y，Y[b,a] -= y
* 受控源 i(d→s) = gm·(vg − vs)：Y[d,g] += gm，Y[d,s] -= gm，Y[s,g] -= gm，Y[s,s] += gm
* 电容进 C 矩阵，电阻进 G 矩阵；电感写成支路方程 v − sL·i = 0
* MOS = gm + gmb + gds + Cgs + Cgd + Cgb + Cdb + Csb，NMOS 与 PMOS 装配相同

化简成状态空间时，电压源的支路行不含自己的电流，会让“代数块”奇异。所以这里不保留电压源支路，
而是把受约束的节点电压写成其他节点的线性组合（节点变换）：

    接地电压源：       v_k = E
    反馈闭环：         v_k = E + β·v(out)
    浮空电压源 / R = 0：v_a = v_b + E     （KCL_a 并入 KCL_b，源电流相互抵消）
    压控电压源：       v_a = v_b + gain·(v_c − v_d) + E

方程只保留自由节点的 KCL（加并入的行）和电感支路方程。这与手算时“偏置节点视为交流地”是同一回事。

“偏置一变，gm、r0 和电容全部重算”体现在每次都重新调用 :meth:`Mna.stamp`。
"""
from __future__ import annotations

import numpy as np

from .netlist import GROUND, Circuit


class Mna:
    """(G + sC)·x = b(s)。x = [自由节点电压 …, 支路电流（电感）…]。"""

    def __init__(self, circ: Circuit, open_sources=(), keep_sources=()):
        self.circ = circ
        self.open = {s.lower() for s in open_sources}
        self.keep = {s.lower() for s in keep_sources}
        self.all = list(circ.nodes)
        self.na = len(self.all)
        self.ai = {n: i for i, n in enumerate(self.all)}
        # 依赖关系：节点 → {"coef": {节点: 系数}, "src": 驱动源, "merge": KCL 并入的节点}
        self.dep: dict[str, dict] = {}

        def depend(node: str, coef: dict, src: str | None, merge: str | None) -> None:
            if node == GROUND:
                return
            if node in self.dep:
                raise ValueError(f"节点 {node} 被两个约束同时定义（电压源并联、R = 0 与电压源并联，或电压源环路）")
            self.dep[node] = {"coef": coef, "src": src, "merge": merge}

        self.inductors: list = []
        for e in circ.elems:
            name = e.name.lower()
            if name in self.open:
                continue
            a, b = e.nodes
            if e.kind == "V":
                if a == GROUND or b == GROUND:
                    depend(b if a == GROUND else a, {}, name, None)
                else:
                    k, o = (a, b) if a not in self.dep else (b, a)
                    depend(k, {o: 1.0}, name, o)
            elif e.kind == "R" and e.value == 0:
                if a != GROUND and b != GROUND:
                    k, o = (a, b) if a not in self.dep else (b, a)
                    depend(k, {o: 1.0}, None, o)
            elif e.kind == "E":
                if a == GROUND or b == GROUND:
                    node = b if a == GROUND else a
                    sgn = 1.0 if a != GROUND else -1.0
                    depend(node, {e.nodes[2]: sgn * e.gain, e.nodes[3]: -sgn * e.gain}, name, None)
                else:
                    depend(a, {b: 1.0, e.nodes[2]: e.gain, e.nodes[3]: -e.gain}, name, b)
            elif e.kind == "L":
                self.inductors.append(e)
            elif e.kind in ("F", "H"):
                raise NotImplementedError(f"{e.name}: 小信号分析暂不支持流控源 F/H，请改用压控源 E/G")
        self.nodes = [n for n in self.all if n not in self.dep]     # 自由节点
        self.index = {n: i for i, n in enumerate(self.nodes)}
        self.branch = {e.name.lower(): len(self.nodes) + k for k, e in enumerate(self.inductors)}
        self.n = len(self.nodes)
        self.N = self.n + len(self.inductors)
        self.M = self.na + len(self.inductors)                     # 全尺寸（含受约束节点的行）
        self.Gall = np.zeros((self.M, self.M))
        self.Call = np.zeros((self.M, self.M))
        self.G = np.zeros((self.N, self.N))
        self.C = np.zeros((self.N, self.N))
        self._base = {k: dict(d["coef"]) for k, d in self.dep.items()}
        self._build()

    # ------------------------------------------------------------------ 节点变换
    def _build(self) -> None:
        """由依赖关系构造 T（未知量 → 全部节点电压）和 S（保留哪些方程）。"""
        for k, d in self.dep.items():
            for t in d["coef"]:
                if t in self.dep:
                    raise ValueError(f"约束链 {k} ← {t}：受约束节点不能依赖另一个受约束节点")
        T = np.zeros((self.M, self.N))
        for node, i in self.index.items():
            T[self.ai[node], i] = 1.0
        for k, d in self.dep.items():
            for t, c in d["coef"].items():
                if t != GROUND:
                    T[self.ai[k]] += c * T[self.ai[t]]
        for j in range(len(self.inductors)):
            T[self.na + j, self.n + j] = 1.0
        S = np.zeros((self.N, self.M))
        for node, i in self.index.items():
            S[i, self.ai[node]] = 1.0
        for j in range(len(self.inductors)):
            S[self.n + j, self.na + j] = 1.0
        for k, d in self.dep.items():                     # 浮空源：把受约束节点的 KCL 并入另一端
            if d["merge"] is not None and d["merge"] in self.index:
                S[self.index[d["merge"]], self.ai[k]] = 1.0
        self.T, self.S = T, S
        self._reduce()

    def _reduce(self) -> None:
        self.G = self.S @ self.Gall @ self.T
        self.C = self.S @ self.Call @ self.T

    # ------------------------------------------------------------------ 下标与读数
    def idx(self, node: str) -> int | None:
        """自由节点的未知量下标；地或受约束节点返回 None。"""
        return self.index.get(node)

    @property
    def fixed(self) -> dict[str, str]:
        """由电压源直接驱动、不带系数关系的节点 → 源名。"""
        return {k: d["src"] for k, d in self.dep.items() if d["src"] and not d["coef"]}

    def node_source(self, node: str) -> str | None:
        d = self.dep.get(node)
        return d["src"] if d else None

    def v(self, x: np.ndarray, node: str, excited: str | None = None) -> complex:
        """由解向量读节点电压（只有 ``excited`` 这一个源取单位激励，其余置零）。"""
        i = self.index.get(node)
        if i is not None:
            return complex(x[i])
        if node == GROUND:
            return 0.0j
        d = self.dep[node]
        val = 1.0 if (d["src"] and d["src"] == (excited or "").lower()) else 0.0
        for t, c in d["coef"].items():
            val += c * self.v(x, t, excited)
        return val

    # ------------------------------------------------------------------ 装配
    @staticmethod
    def _stamp_admit(Y, ai, a: str, b: str, y: float) -> None:
        ia, ib = ai.get(a), ai.get(b)
        if ia is not None:
            Y[ia, ia] += y
            if ib is not None:
                Y[ia, ib] -= y
        if ib is not None:
            Y[ib, ib] += y
            if ia is not None:
                Y[ib, ia] -= y

    def stamp(self, ops: list, gm_override: dict | None = None, feedback: dict | None = None,
              cmfb_ac: dict | None = None) -> "Mna":
        """按工作点重新线性化。

        gm_override: {器件名: gm}，返回比法断开环路时用它替换某个受控源的跨导（默认 0）。
        feedback: {"source": 反相输入端的电压源, "beta": β, "out": [(节点, 系数), …]}，
                  把该源驱动的节点改成 v = E + β·v(out)，环路真正闭合。
        cmfb_ac: {"drive": 源名, "gain": A, "sense": 节点, "sign": 灵敏度符号}，有限增益共模反馈。
        """
        G, C, circ, ai = self.Gall, self.Call, self.circ, self.ai
        G[:, :] = 0.0
        C[:, :] = 0.0
        gm_override = {k.lower(): v for k, v in (gm_override or {}).items()}
        by_name = {o.name.lower(): o for o in ops}

        # ---- MOS ----
        for m in circ.moses:
            op = by_name.get(m.name.lower())
            if op is None:
                continue
            jg, jd, js, jb = op.jac
            if m.name.lower() in gm_override:
                jg = gm_override[m.name.lower()]
                js = -(jg + jd + jb)                     # 四个端子的电导之和保持为零
            cols = ((m.g, jg), (m.d, jd), (m.s, js), (m.b, jb))
            for node, sign in ((m.d, 1.0), (m.s, -1.0)):
                ri = ai.get(node)
                if ri is None:
                    continue
                for cn, val in cols:
                    ci = ai.get(cn)
                    if ci is not None:
                        G[ri, ci] += sign * val
            self._stamp_admit(C, ai, m.g, m.s, op.cgs)
            self._stamp_admit(C, ai, m.g, m.d, op.cgd)
            self._stamp_admit(C, ai, m.g, m.b, op.cgb)
            self._stamp_admit(C, ai, m.d, m.b, op.cdb)
            self._stamp_admit(C, ai, m.s, m.b, op.csb)

        # ---- 其它元件 ----
        for e in circ.elems:
            k = e.kind
            name = e.name.lower()
            if name in self.open:
                continue
            a, b = e.nodes
            ia, ib = ai.get(a), ai.get(b)
            if k == "R" and e.value > 0:
                self._stamp_admit(G, ai, a, b, 1.0 / e.value)
            elif k == "C" and e.value > 0:
                self._stamp_admit(C, ai, a, b, e.value)
            elif k == "L":                               # v(a) − v(b) − sL·i = 0
                br = self.na + self.branch[name] - self.n
                for ii, s in ((ia, 1.0), (ib, -1.0)):
                    if ii is not None:
                        G[br, ii] += s
                        G[ii, br] += s
                C[br, br] -= e.value
            elif k == "G":                               # i(a→b) = gain·(vc − vd)
                ic, id_ = ai.get(e.nodes[2]), ai.get(e.nodes[3])
                for ii, s in ((ia, 1.0), (ib, -1.0)):
                    if ii is not None:
                        if ic is not None:
                            G[ii, ic] += s * e.gain
                        if id_ is not None:
                            G[ii, id_] -= s * e.gain

        # ---- 约束关系里带系数的部分：反馈闭环、有限增益共模反馈 ----
        extra: dict[str, dict] = {}
        if feedback:
            node = self._driven_node(feedback["source"])
            extra.setdefault(node, {}).update({n: feedback["beta"] * c for n, c in feedback["out"] if n != GROUND})
        if cmfb_ac:
            node = self._driven_node(cmfb_ac["drive"])
            extra.setdefault(node, {})[cmfb_ac["sense"]] = cmfb_ac["sign"] * cmfb_ac["gain"]
        for k, d in self.dep.items():
            d["coef"] = {**self._base[k], **extra.get(k, {})}
        self._reduce()
        self._build()
        return self

    def _driven_node(self, source: str) -> str:
        src = str(source).lower()
        for k, d in self.dep.items():
            if d["src"] == src:
                return k
        raise ValueError(f"{source!r} 不是驱动某个节点的电压源")

    # ------------------------------------------------------------------ 激励与求解
    def _full_rhs(self, excited: str | None, ac: float) -> tuple[np.ndarray, np.ndarray]:
        """全尺寸右端项的 (b0, b1)：b(s) = b0 + s·b1。"""
        b0 = np.zeros(self.M, dtype=complex)
        b1 = np.zeros(self.M, dtype=complex)
        if excited:
            e = self.circ.elem(excited)
            name = e.name.lower()
            if name in self.open:
                return self.S @ b0, self.S @ b1
            if e.kind == "V":
                t = np.zeros(self.M, dtype=complex)
                for k, d in self.dep.items():
                    if d["src"] == name:
                        t[self.ai[k]] = ac
                b0 -= self.Gall @ t
                b1 -= self.Call @ t
            elif e.kind == "I":
                ia, ib = self.ai.get(e.nodes[0]), self.ai.get(e.nodes[1])
                if ia is not None:
                    b0[ia] -= ac                    # J 从 n+ 经源内部流向 n−
                if ib is not None:
                    b0[ib] += ac
        return self.S @ b0, self.S @ b1

    def source_vector(self, name: str, ac: float = 1.0, phase: float = 0.0, s: complex = 0j) -> np.ndarray:
        """独立源取单位激励、其余独立源置零时的右端项。"""
        b0, b1 = self._full_rhs(name, ac * np.exp(1j * phase))
        return b0 + s * b1

    def inject(self, nodes) -> np.ndarray:
        """端口测试电流：向 nodes[0] 注入 1 A，从 nodes[1] 抽出 1 A（默认地）。

        注入节点必须是自由节点（由电压源驱动的节点电压不会因电流而变，阻抗为 0）；
        抽出端可以是地或受约束节点，那部分电流由电源吸收。"""
        b = np.zeros(self.M)
        p = nodes[0]
        q = nodes[1] if len(nodes) > 1 and nodes[1] else GROUND
        if p == GROUND or p in self.dep:
            raise ValueError(f"端口节点 {p!r} 由电压源驱动：量阻抗前把该源放进 open_sources")
        b[self.ai[p]] += 1.0
        iq = self.ai.get(q)                           # 全尺寸下标；受约束节点由 S 吸收或并入
        if iq is not None:
            b[iq] -= 1.0
        return self.S @ b

    def out_value(self, x: np.ndarray, out, excited: str | None = None) -> complex:
        """输出 y = Σ coef·v(node)。"""
        return sum(coef * self.v(x, node, excited) for node, coef in out)

    def out_vector(self, out) -> np.ndarray:
        """输出向量 c（未知量空间）：y = cᵀx + 直通项。"""
        c = np.zeros(self.N)
        for node, coef in out:
            i = self.index.get(node)
            if i is not None:
                c[i] += coef
            elif node in self.dep:
                c += coef * self.T[self.ai[node]]
        return c

    def out_direct(self, out, source: str | None) -> float:
        """输出落在受约束节点上时的直通项（该节点由 ``source`` 驱动时为 1）。"""
        return sum(coef for node, coef in out
                   if node in self.dep and self.dep[node]["src"] and self.dep[node]["src"] == (source or "").lower())

    def solve(self, s: complex, B) -> np.ndarray:
        A = self.G + s * self.C
        try:
            return np.linalg.solve(A, B)
        except np.linalg.LinAlgError:
            return np.linalg.lstsq(A, B, rcond=None)[0]
