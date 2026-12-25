"""拓扑识别与手算对照：认出电路的连接方式，按连接方式选手算公式，与 MNA 的精确结果并列。

流程（也就是《电路分析方法》文档里的步骤）：

1. 找交流地：地、被电压源直接驱动的节点（输入源驱动的节点算信号节点，不算交流地）。
2. 给每个导通管子定角色：差分对、共源、共栅（cascode）、共漏、二极管接法、电流镜输出、电流源。
3. 把角色组合成块：电流镜、尾电流、cascode 对、米勒电容，再认出整体拓扑
   （五管 OTA、套筒式/折叠式共源共栅、两级米勒运放……）。
4. 按连接方式取对应的手算公式（长沟道近似），给出每级的 Gm、Rout 和特征频率。

手算只是解释工具：真值永远是 MNA 的结果。两者差得多，说明有手算公式没覆盖到的效应
（尾节点不是虚地、寄生电容、沟道长度调制、体效应……），这正是要告诉用户的信息。
"""
from __future__ import annotations

import math

from . import mna as M
from .netlist import GROUND
from .units import db, eng

TWO_PI = 2.0 * math.pi
INF = float("inf")

ROLE_CN = {
    "diode": "二极管接法", "mirror_out": "电流镜输出", "current_source": "电流源", "cg": "共栅（cascode 管）",
    "cs": "共源", "diff_pair": "共源（差分对）", "sf": "共漏（源跟随）", "off": "截止",
}
TYPES = {
    "5t": ("五管 OTA", "five-transistor OTA"),
    "telescopic": ("套筒式共源共栅放大器", "telescopic cascode amplifier"),
    "folded": ("折叠式共源共栅放大器", "folded-cascode amplifier"),
    "diff-pair": ("差分放大器", "differential pair"),
    "cs": ("共源放大器", "common-source amplifier"),
    "cascode": ("共源共栅放大器", "cascode amplifier"),
    "sf": ("源跟随器", "source follower"),
    "two-stage-miller": ("两级米勒运放", "two-stage Miller op-amp"),
    "two-stage": ("两级放大器", "two-stage amplifier"),
    "multi-stage": ("多级放大器", "multi-stage amplifier"),
    "unknown": ("未识别", "unrecognized"),
}


def _par(vals):
    g = 0.0
    for v in vals:
        if v and v > 0 and math.isfinite(v):
            g += 1.0 / v
    return INF if g == 0.0 else 1.0 / g


def _r0(o) -> float:
    return 1.0 / o.gds if o.gds > 0 else INF


class Topology:
    def __init__(self, circ, d, inputs=None):
        self.circ, self.d = circ, d
        self.ops = {o.name.lower(): o for o in d.ops}
        self.mos = {m.name.lower(): m for m in circ.moses}
        self.on = [m.name.lower() for m in circ.moses if self.ops.get(m.name.lower()) is not None and self.ops[m.name.lower()].id > 1e-12]
        self.inputs = [s.lower() for s in (inputs if inputs is not None else circ.inps)]
        self.L = M.Mna(circ)
        self.fixed = {GROUND}                              # 交流地（输入节点除外）
        for k, dep in self.L.dep.items():
            if dep["src"] and dep["src"] not in self.inputs:
                self.fixed.add(k)
        self.gnd_ac = set(self.fixed) | {k for k, dep in self.L.dep.items() if dep["src"] in self.inputs}
        self.roles: dict[str, str] = {}
        self.pairs: dict[str, str] = {}
        self.mirror_of: dict[str, str] = {}
        self._classify()

    # ------------------------------------------------------------------ 角色
    def _classify(self) -> None:
        mos, on, fx = self.mos, self.on, self.fixed.__contains__
        for i, a in enumerate(on):                         # 差分对：同类型、源极共点、两个栅极都是信号
            ma = mos[a]
            if fx(ma.g) or fx(ma.s):
                continue
            for b in on[i + 1:]:
                mb = mos[b]
                if mb.type == ma.type and mb.s == ma.s and mb.g != ma.g and mb.d != ma.d and not fx(mb.g):
                    self.pairs[a], self.pairs[b] = b, a
        for a in on:                                       # 电流镜：二极管接法 + 同栅同源的管子
            if mos[a].g == mos[a].d:
                for b in on:
                    if b != a and mos[b].type == mos[a].type and mos[b].g == mos[a].g and mos[b].s == mos[a].s:
                        self.mirror_of[b] = a
        for n in on:
            m = mos[n]
            if m.g == m.d:
                role = "diode"
            elif n in self.pairs:
                role = "diff_pair"
            elif n in self.mirror_of:
                role = "mirror_out"
            elif fx(m.g) and fx(m.s):
                role = "current_source"
            elif fx(m.g):
                role = "cg"
            elif fx(m.s):
                role = "cs"
            elif fx(m.d):
                role = "sf"
            else:
                role = "cs"                                # 源极带负反馈（电阻或电流源）的共源
            self.roles[n] = role

    # ------------------------------------------------------------------ 视察法电阻、电容
    def r_drain(self, k: str, visited=tuple()) -> float:
        """从管子 k 的漏极看进去的电阻。只有共栅管（栅极交流接地）才乘上源极那边阻抗的倍数。"""
        m, o, role = self.mos[k], self.ops[k], self.roles[k]
        r0 = _r0(o)
        if role == "diode":
            return _par([r0, 1.0 / o.gm if o.gm > 0 else INF])
        if role == "cg" and m.s not in self.fixed:
            Rs = self.r_node(m.s, exclude=k, visited=visited + (k,))
            gmb = o.gmb if m.b in self.fixed else 0.0
            return r0 + Rs + (o.gm + gmb) * r0 * Rs
        return r0

    def r_node(self, node: str, exclude=None, visited=tuple()) -> float:
        """节点对交流地的电阻：各管漏极看进去的电阻并联，加上对交流地的电阻。"""
        if node in self.fixed:
            return 0.0
        g = 0.0
        for k in self.on:
            if k == exclude or k in visited:
                continue
            m, o = self.mos[k], self.ops[k]
            if m.d == node:
                r = self.r_drain(k, visited + (node,))
                if r and math.isfinite(r):
                    g += 1.0 / r
            elif m.s == node and m.g in self.fixed and self.roles[k] == "cg":     # 从源极看进共栅管 ≈ 1/gm
                g += o.gm + o.gds
        for e in self.circ.elems:
            if e.kind == "R" and e.value > 0 and node in e.nodes:
                other = e.nodes[1] if e.nodes[0] == node else e.nodes[0]
                if other in self.fixed:
                    g += 1.0 / e.value
        return INF if g == 0.0 else 1.0 / g

    def c_node(self, node: str) -> tuple[float, float]:
        """节点上的电容：(对交流地的总电容, 与其它信号节点之间的耦合电容)。"""
        cg = cpl = 0.0
        for e in self.circ.elems:
            if e.kind == "C" and e.value > 0 and node in e.nodes:
                other = e.nodes[1] if e.nodes[0] == node else e.nodes[0]
                if other in self.gnd_ac:
                    cg += e.value
                else:
                    cpl += e.value
        for k in self.on:
            m, o = self.mos[k], self.ops[k]
            for a, b, c in ((m.d, m.b, o.cdb), (m.s, m.b, o.csb), (m.g, m.s, o.cgs), (m.g, m.d, o.cgd), (m.g, m.b, o.cgb)):
                if c <= 0:
                    continue
                if a == node and b in self.gnd_ac:
                    cg += c
                elif b == node and a in self.gnd_ac:
                    cg += c
        return cg, cpl

    # ------------------------------------------------------------------ 信号参与度
    def _signal(self, inv, noninv) -> None:
        """单位差分输入（v+ = +0.5，v− = −0.5）时每个管子的 (vgs, vds)。"""
        self.sig, self.inv, self.noninv = {}, inv, noninv
        L, ins = self.L, self.inputs
        if not ins or self.out is None:
            return
        out = [(self.out, 1.0)]
        if len(ins) >= 2:
            if not (inv and noninv):
                h = [L.out_value(L.solve(0.0, L.source_vector(s)), out, excited=s).real for s in ins[:2]]
                noninv, inv = (ins[0], ins[1]) if h[0] >= h[1] else (ins[1], ins[0])
            b = 0.5 * (L.source_vector(noninv) - L.source_vector(inv))
        else:
            b = L.source_vector(ins[0])
        x = L.solve(0.0, b)
        for k, m in self.mos.items():
            if k in self.ops:
                self.sig[k] = ((L.v(x, m.g) - L.v(x, m.s)).real, (L.v(x, m.d) - L.v(x, m.s)).real)

    # ------------------------------------------------------------------ 逐级追踪
    def _driver(self, node: str):
        """驱动节点 node 的“放大管”：漏极在 node 上的共源/差分对管，或它上面的共栅管的下面那只。"""
        cand = [k for k in self.on if self.mos[k].d == node]
        for k in cand:
            if self.roles[k] == "cg":
                base = [b for b in self.on if self.mos[b].d == self.mos[k].s and self.roles[b] in ("cs", "diff_pair")]
                if base:
                    return {"driver": base[0], "cascode": k}
        sig = [k for k in cand if self.roles[k] in ("cs", "diff_pair")]
        if not sig:
            return None
        return {"driver": sig[0], "cascode": None, "push_pull": sig[1:] if len(sig) > 1 else []}

    def _walk(self, out: str) -> list:
        stages, node = [], out
        for _ in range(4):
            drv = self._driver(node)
            if drv is None:
                break
            st = {"output": node, **drv}
            stages.append(st)
            g = self.mos[drv["driver"]].g
            if self.roles[drv["driver"]] == "diff_pair" or g in self.gnd_ac:
                break
            up = self._driver(g)
            if up is None or up["driver"] == drv["driver"]:
                break
            node = g
        stages.reverse()
        for i, st in enumerate(stages, 1):
            st["index"] = i
        return stages

    def _loads(self, stages: list) -> None:
        for st in stages:
            drv, node = st["driver"], st["output"]
            skip = {drv, st.get("cascode")} | set(st.get("push_pull") or [])
            st["loads"] = [{"device": k, "role": ROLE_CN[self.roles[k]], "ro": self.r_drain(k)}
                           for k in self.on if self.mos[k].d == node and k not in skip
                           and self.roles[k] in ("current_source", "mirror_out", "cg", "diode")]
            for ld in st["loads"]:
                ld["device"] = self._label(ld["device"])
            for e in self.circ.elems:
                if e.kind == "R" and e.value > 0 and node in e.nodes:
                    other = e.nodes[1] if e.nodes[0] == node else e.nodes[0]
                    if other in self.gnd_ac:
                        st["loads"].append({"device": e.name, "role": "电阻负载", "ro": e.value})
            o = self.ops[drv]
            st["Gm"] = o.gm
            st["Rout"] = self.r_node(node)
            st["gain"] = o.gm * st["Rout"] if math.isfinite(st["Rout"]) else INF
            st["gain_db"] = db(st["gain"])
            st["current"] = o.id
            st["pair"] = sorted([drv, self.pairs[drv]]) if drv in self.pairs else None
            st["gate"] = self.mos[drv].g
            st["input"] = (sorted(self.mos[x].g for x in st["pair"]) if st["pair"] else [st["gate"]])
            tail = [k for k in self.on if self.mos[k].d == self.mos[st["pair"][0]].s] if st["pair"] else []
            tail = [k for k in tail if self.roles[k] == "cg" and any(self.mos[b].d == self.mos[k].s for b in self.on)] + \
                   [k for k in tail if self.roles[k] == "current_source"]
            if tail:
                k = tail[0]
                st["tail"] = self._tail_base(k)
            elif st["pair"]:
                src = self.mos[st["pair"][0]].s
                ie = [e for e in self.circ.elems if e.kind == "I" and src in e.nodes]
                if ie:
                    st["tail"] = ie[0].name
            st["kind"] = self._kind(st)

    def _tail_base(self, k: str) -> str:
        """尾电流管子（如果上面还有共栅管，取下面那只电流源）。"""
        base = [b for b in self.on if self.mos[b].d == self.mos[k].s and self.roles[b] == "current_source"]
        return base[0] if base else k

    def _current(self, name: str) -> float | None:
        if name in self.ops:
            return self.ops[name].id
        e = self.circ.elem(name)
        return abs(e.dc) if e is not None else None

    def _kind(self, st: dict) -> str:
        drv = st["driver"]
        names = "、".join(self._label(x) for x in ([st.get("cascode")] if st.get("cascode") else []) + [drv] + (st.get("push_pull") or []))
        if st["pair"]:
            head = "差分对 %s" % "、".join(self._label(x) for x in st["pair"])
            if st.get("cascode"):
                head += " + 共栅管 %s" % self._label(st["cascode"])
        elif self.roles[drv] == "sf":
            head = "源跟随器 %s" % self._label(drv)
        else:
            head = ("共源共栅 " if st.get("cascode") else "共源 ") + names
        if not st["loads"]:
            return head + "（无源负载）"
        return head + " + " + "、".join(sorted({x["role"] for x in st["loads"]})) + "负载"

    def _label(self, k: str) -> str:
        return self.circ.mos(k).name if k in self.ops else k

    # ------------------------------------------------------------------ 米勒电容
    def _miller(self, stages: list):
        if not stages:
            return None
        last = stages[-1]
        g, out = self.mos[last["driver"]].g, last["output"]
        for e in self.circ.elems:
            if e.kind != "C" or e.value <= 0 or out not in e.nodes:
                continue
            a = e.nodes[1] if e.nodes[0] == out else e.nodes[0]
            if a == g:
                return {"cap": e.name, "cc": e.value, "res": None, "rz": 0.0}
            for r in self.circ.elems:
                if r.kind == "R" and a in r.nodes and g in r.nodes:
                    return {"cap": e.name, "cc": e.value, "res": r.name, "rz": r.value}
        return None

    # ------------------------------------------------------------------ 整体拓扑
    def _identify(self, stages: list, miller) -> str:
        n = len(stages)
        if n == 0:
            return "unknown"
        first = stages[0]
        if n >= 2:
            return "two-stage-miller" if miller else "two-stage"
        if first["pair"]:
            a, b = first["pair"]
            ma, mb = self.mos[a], self.mos[b]

            top_a = [k for k in self.on if self.roles[k] == "cg" and self.mos[k].s == ma.d and self.mos[k].type == ma.type]
            top_b = [k for k in self.on if self.roles[k] == "cg" and self.mos[k].s == mb.d and self.mos[k].type == mb.type]
            if top_a and top_b:
                return "telescopic"
            for x in (ma, mb):                             # 折叠：异型共栅管 + 异型电流源接在差分对漏极
                fold = [k for k in self.on if self.roles[k] == "cg" and self.mos[k].s == x.d and self.mos[k].type != x.type]
                src = [k for k in self.on if self.roles[k] == "current_source" and self.mos[k].d == x.d and self.mos[k].type != x.type]
                if fold and src:
                    return "folded"
            mirror_load = [x for x in first["loads"] if self.roles.get(x["device"].lower()) == "mirror_out"]
            if mirror_load and all(x["device"].lower() in self.mirror_of for x in mirror_load):
                return "5t"
            return "diff-pair"
        role = self.roles[first["driver"]]
        if role == "sf":
            return "sf"
        return "cascode" if first.get("cascode") else "cs"

    # ------------------------------------------------------------------ 手算
    def _node_rc(self) -> list:
        rows = []
        tails = {self.mos[a].s for a in self.pairs}
        for n in self.L.nodes:
            R = self.r_node(n)
            cg, cpl = self.c_node(n)
            tau = R * (cg + cpl) if math.isfinite(R) else None
            rows.append({"node": n, "r_ohm": R if math.isfinite(R) else None, "c_ground_f": cg, "c_coupling_f": cpl,
                         "tau_s": tau, "f_hz": 1.0 / (TWO_PI * tau) if tau and tau > 0 else None, "cm_tail": n in tails})
        rows.sort(key=lambda r: (r["f_hz"] is None, r["f_hz"] or 0.0))
        return rows

    def _hand(self, stages: list, miller) -> dict:
        H, n = {"formulas": []}, len(stages)
        if n == 0 or self.out is None:
            return H
        out, last = self.out, stages[-1]
        cL, _ = self.c_node(out)
        i_out = last["current"]
        i_tail = self._current(stages[0]["tail"]) if stages[0].get("tail") else stages[0]["current"]
        if n == 1:
            Gm, R = last["Gm"], last["Rout"]
            if not (Gm > 0 and math.isfinite(R) and R > 0):
                return H
            H["a0"] = Gm * R
            H["p1_hz"] = 1.0 / (TWO_PI * R * cL)
            H["gbw_hz"] = Gm / (TWO_PI * cL)
            ps = [r["f_hz"] for r in self.node_rc if r["node"] != out and not r["cm_tail"] and r["f_hz"]]
            H["p_other_hz"] = ps
            H["pm_deg"] = 90.0 - sum(math.degrees(math.atan(H["gbw_hz"] / p)) for p in ps)
            H["sr"] = (i_tail / cL) if i_tail else None
            H["formulas"] = ["A0 = Gm·Rout", "p1 = 1/(2π·Rout·CL)", "GBW = Gm/(2π·CL)", "PM ≈ 90° − Σarctan(GBW/p_i)", "SR = I_tail/CL"]
        elif n == 2 and miller:
            s1, s2 = stages
            R1, R2 = s1["Rout"], s2["Rout"]
            gm1, gm6 = s1["Gm"], s2["Gm"]
            Cc, Rz = miller["cc"], miller["rz"]
            if not all(math.isfinite(x) and x > 0 for x in (R1, R2, gm1, gm6)):
                return H
            H["a1"], H["a2"] = gm1 * R1, gm6 * R2
            H["a0"] = H["a1"] * H["a2"]
            H["p1_hz"] = 1.0 / (TWO_PI * R1 * gm6 * R2 * Cc)
            H["p2_hz"] = gm6 / (TWO_PI * (cL + Cc))
            H["gbw_hz"] = gm1 / (TWO_PI * Cc)
            if Rz == 0.0:
                H["z_hz"], H["z_rhp"] = gm6 / (TWO_PI * Cc), True
            else:
                d = 1.0 / gm6 - Rz
                H["z_hz"] = 1.0 / (TWO_PI * Cc * abs(d)) if abs(d) > 1e-9 * Rz + 1e-12 else None
                H["z_rhp"] = d > 0
            pm = 90.0 - math.degrees(math.atan(H["gbw_hz"] / H["p2_hz"]))
            if H.get("z_hz"):
                pm -= math.degrees(math.atan(H["gbw_hz"] / H["z_hz"])) * (1.0 if H["z_rhp"] else -1.0)
            H["pm_deg"] = pm
            i6 = i_out
            sr = []
            if i_tail:
                sr.append(i_tail / Cc)
            if i6 and cL:
                sr.append(i6 / cL)
            H["sr"] = min(sr) if sr else None
            H["formulas"] = ["A1 = gm1·R1，A2 = gm6·R2，A0 = A1·A2", "p1 = 1/(2π·R1·gm6·R2·Cc)",
                             "p2 ≈ gm6/(2π·CL)", "z = 1/[2π·Cc·(1/gm6 − Rz)]（Rz = 0 时是右半平面零点）",
                             "GBW = gm1/(2π·Cc)", "PM ≈ 90° − arctan(GBW/p2) − arctan(GBW/|z|)",
                             "SR = min(I_tail/Cc, I_2/CL)"]
        else:
            gains = [s["gain"] for s in stages]
            if not all(math.isfinite(g) and g > 0 for g in gains):
                return H
            a0 = 1.0
            for g in gains:
                a0 *= g
            H["a0"] = a0
            H["stage_gain"] = gains
            taus = [(s["Rout"] * self.c_node(s["output"])[0], s["output"]) for s in stages]
            H["p1_hz"] = 1.0 / (TWO_PI * max(t for t, _ in taus))
            H["gbw_hz"] = H["p1_hz"] * a0
            H["sr"] = None
            H["formulas"] = ["A0 = Π Gi·Ri", "p1 ≈ 1/(2π·max Ri·Ci)（各级节点时间常数中最大的一个）", "GBW ≈ A0·p1"]
        for k in ("a0", "a1", "a2"):
            if k in H:
                H[k + "_db"] = db(H[k])
        return H

    # ------------------------------------------------------------------ 汇总
    def run(self, inv=None, noninv=None) -> dict:
        outs = [o.lower() for o in self.circ.outs if o.lower() != GROUND]
        self.out = outs[0] if outs else None
        self._signal(inv, noninv)
        stages = self._walk(self.out) if self.out else []
        self._loads(stages)
        miller = self._miller(stages) if stages else None
        self.node_rc = self._node_rc()
        typ = self._identify(stages, miller) if stages else "unknown"
        hand = self._hand(stages, miller)
        devices = []
        for m in self.circ.moses:
            k = m.name.lower()
            o = self.ops.get(k)
            role = self.roles.get(k, "off")
            vg, vd = self.sig.get(k, (0.0, 0.0))
            devices.append({"name": m.name, "role": role, "role_cn": ROLE_CN.get(role, role), "mirror_input": self.mirror_of.get(k),
                            "pair": self.circ.mos(self.pairs[k]).name if k in self.pairs else None,
                            "sig_vgs": vg, "sig_vds": vd, "on": k in self.on})
        blocks = [{"kind": "mirror", "input": self._label(a), "outputs": [self._label(b) for b in self.mirror_of if self.mirror_of[b] == a]}
                  for a in sorted(set(self.mirror_of.values()))]
        blocks += [{"kind": "cascode", "top": self._label(k), "base": self._label(next((b for b in self.on if self.mos[b].d == self.mos[k].s and self.roles[b] in ("cs", "diff_pair", "current_source")), ""), )}
                   for k in self.on if self.roles[k] == "cg"]
        cn, en = TYPES[typ]
        if typ == "multi-stage":
            cn, en = f"{len(stages)} 级放大器", f"{len(stages)}-stage amplifier"
        return {
            "type": typ, "type_cn": cn, "type_en": en, "stages": stages, "miller": miller, "hand": hand,
            "node_rc": self.node_rc, "slew_rate": hand.get("sr"), "devices": devices, "blocks": blocks,
            "inverting": self.inv, "noninverting": self.noninv, "output": self.out,
        }


def describe(circ, d, inputs=None, inv=None, noninv=None) -> dict:
    """识别拓扑。识别失败不影响主分析，返回 type = unknown 并带上原因。"""
    try:
        return Topology(circ, d, inputs).run(inv, noninv)
    except Exception as ex:                                # noqa: BLE001
        return {"type": "unknown", "type_cn": TYPES["unknown"][0], "type_en": TYPES["unknown"][1], "error": f"{type(ex).__name__}: {ex}",
                "stages": [], "devices": [], "blocks": [], "hand": {}, "node_rc": [], "miller": None, "slew_rate": None}


def text(info: dict) -> str:
    """给人读的拓扑说明（含手算公式与数值）。"""
    L = [f"拓扑：{info.get('type_cn', '未识别')}" + (f"（{info['type_en']}）" if info.get("type_en") else "")]
    if info.get("error"):
        L.append(f"  识别中断：{info['error']}")
    for s in info.get("stages", []):
        L.append(f"  第 {s['index']} 级：{s['kind']} → 输出 {s['output']}；Gm = {eng(s.get('Gm'), 'S')}，Rout = {eng(s.get('Rout'), 'Ω')}，"
                 f"增益 {s.get('gain_db', float('nan')):.1f} dB，电流 {eng(s.get('current'), 'A')}"
                 + (f"，尾电流 {s['tail']}" if s.get("tail") else ""))
        if s.get("loads"):
            L.append("         负载：" + "，".join(f"{x['device']}({x['role']}，{eng(x['ro'], 'Ω')})" for x in s["loads"]))
    mi = info.get("miller")
    if mi:
        L.append(f"  米勒补偿：{mi['cap']} = {eng(mi['cc'], 'F')}" + (f"，串联 {mi['res']} = {eng(mi['rz'], 'Ω')}" if mi.get("res") else "（无调零电阻）"))
    h = info.get("hand") or {}
    if "a0" in h:
        parts = [f"A0 = {h['a0_db']:.1f} dB", f"p1 = {eng(h.get('p1_hz'), 'Hz')}", f"GBW = {eng(h.get('gbw_hz'), 'Hz')}"]
        if h.get("p2_hz"):
            parts.append(f"p2 = {eng(h['p2_hz'], 'Hz')}")
        if h.get("z_hz"):
            parts.append(f"z = {eng(h['z_hz'], 'Hz')}（{'右半平面' if h.get('z_rhp') else '左半平面'}）")
        if h.get("pm_deg") is not None:
            parts.append(f"PM ≈ {h['pm_deg']:.0f}°")
        if h.get("sr"):
            parts.append(f"SR ≈ {h['sr'] * 1e-6:.2f} V/µs")
        L.append("  手算（长沟道近似）：" + "；".join(parts))
    for f in h.get("formulas", []):
        L.append(f"      {f}")
    roles = [f"{x['name']} {x['role_cn']}" for x in info.get("devices", []) if x.get("on")]
    if roles:
        L.append("  器件角色：" + "，".join(roles))
    return "\n".join(L)
