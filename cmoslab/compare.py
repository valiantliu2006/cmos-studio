"""引擎 ↔ Spectre 对照表。

两边必须是同一张网表、同一个工作点（Spectre 那边用引擎解出的闭环工作点做 nodeset），
否则比出来的差异分不清是模型造成的还是偏置造成的。所有数字都从两边的原始结果里取，不做拟合。

* 直流：节点电压、器件的 ids / vgs / vds / gm / gds / gmbs / 电容（dcOpInfo）；
* 开环 A(s)：Spectre 闭环网表的 ac 解里同时有同相端、反相端和输出，A = v(out) / (v⁺ − v⁻) 直接可算；
* 环路：stb 的 loopGain 曲线和相位裕度 / 增益裕度；
* 闭环 H(s)、阶跃、噪声。

注意 PSF 噪声文件里 "out" / "in" 是 V/√Hz，每个器件的分解块是 V²/Hz（这里只用前者）。
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .netlist import GROUND_NAMES
from .units import db, eng

TWO_PI = 2.0 * math.pi


@dataclass
class Row:
    group: str
    item: str
    engine: float | None
    spectre: float | None
    unit: str = ""

    @property
    def err(self):
        a, b = self.engine, self.spectre
        if a is None or b is None or not (math.isfinite(a) and math.isfinite(b)):
            return None
        den = max(abs(a), abs(b), {"dB": 0.2, "°": 0.2}.get(self.unit, 0.0))   # 接近 0 dB / 0° 时相对误差没意义
        return abs(a - b) / den if den > 0 else 0.0


def _f(v) -> str:
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "—"
    if v == 0:
        return "0"
    a = abs(v)
    if a >= 1e4 or a < 1e-3:
        return f"{v:.4e}"
    return f"{v:.5f}"


def _interp(x, y, xq):
    """按 log10(x) 线性插值一个点；x 范围外返回 None。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if xq < x[0] or xq > x[-1] or x.size < 2:
        return None
    return float(np.interp(math.log10(xq), np.log10(x), y))


def _mag_db(x, H, xq):
    """|H| 的 dB 值在 xq 处（按 log10|H| 对 log10(f) 插值）。"""
    m = np.abs(np.asarray(H, complex))
    v = _interp(x, np.log10(np.maximum(m, 1e-300)), xq)
    return None if v is None else 20.0 * v


def _step_stats(t, y):
    """阶跃响应的终值、10–90% 上升时间、过冲、2% 建立时间。"""
    t, y = np.asarray(t, float), np.asarray(y, float)
    k = max(1, int(len(y) * 0.05))
    fin = float(np.mean(y[-k:]))
    y0 = float(y[0])
    amp = fin - y0
    if abs(amp) < 1e-18:
        return {"final": fin, "rise": None, "overshoot": None, "settle": None}
    sgn = 1.0 if amp > 0 else -1.0

    def _cross(level):
        idx = np.nonzero(sgn * (y - level) >= 0)[0]
        return float(t[idx[0]]) if idx.size else None

    t1, t2 = _cross(y0 + 0.1 * amp), _cross(y0 + 0.9 * amp)
    peak = float(np.max(sgn * (y - y0)))
    over = (peak - abs(amp)) / abs(amp) * 100.0
    out_idx = np.nonzero(np.abs(y - fin) > 0.02 * abs(amp))[0]
    settle = float(t[out_idx[-1]] - t[0]) if out_idx.size and out_idx[-1] < len(y) - 1 else (0.0 if not out_idx.size else None)
    return {"final": fin, "rise": (t2 - t1) if (t1 is not None and t2 is not None) else None,
            "overshoot": max(over, 0.0), "settle": settle}


def compare(res, sp, *, out: str | None = None) -> list:
    """``res`` 是引擎的 :class:`cmoslab.metrics.Analysis`，``sp`` 是 :class:`cmoslab.spectre.SpectreResult`。"""
    rows = []

    def R(g, i, a, b, u=""):
        rows.append(Row(g, i, a, b, u))

    out = (out or (res.setup.get("output") or ["out"])[0]).lower()
    info = sp.info if isinstance(sp.info, dict) else {}
    # ---- 直流
    spdc = {k.lower(): v for k, v in sp.dc.items()}
    for n, v in res.nodes.items():
        if n.lower() not in GROUND_NAMES:
            R("直流", f"v({n})", v, spdc.get(n.lower()), "V")
    # ---- 器件参数（PMOS 引擎记幅值，Spectre 记负数：比幅值）
    sop = {k.lower(): v for k, v in sp.op.items()}
    for d in res.devices:
        o = sop.get(d["name"].lower())
        if not o:
            continue
        items = [("id", "ids", "A"), ("vgs", "vgs", "V"), ("vds", "vds", "V"), ("vth", "vth", "V"),
                 ("gm", "gm", "S"), ("gds", "gds", "S"), ("gmb", "gmbs", "S")]
        if not info.get("fixed_caps"):                           # 固定电容对照时管子自己的电容是关掉的
            items += [("cgs", "cgs", "F"), ("cgd", "cgd", "F"), ("cgb", "cgb", "F"),
                      ("cdb", "cjd" if "cjd" in o else "cbd", "F"), ("csb", "cjs" if "cjs" in o else "cbs", "F")]
        for ek, sk, u in items:
            a, b = d.get(ek), o.get(sk)
            if b is not None and (u == "F" or (d.get("type") == "pmos" and ek in ("id", "vgs", "vds", "vth"))):
                b = abs(b)                                       # PMOS 的电压电流、bsim4 电容矩阵都带符号：比幅值
            R("器件", f"{d['name']}.{sk}", a, b, u)
    # ---- 交流
    ac = sp.ac or {}
    f = ac.get("freq")
    nodes = {k.lower(): v for k, v in (ac.get("nodes") or {}).items()}
    H = nodes.get(out)
    bod = res.curves.get("bode")
    if f is not None and H is not None and bod and len(f) > 2:
        cl = res.curves.get("cl")
        if cl:
            R("闭环 H(s)", "|Hcl| DC", float(cl["mag_db"][0]), _mag_db(f, H, float(f[0])), "dB")
            for fq in (1e3, 1e4, 1e5, 1e6, 1e7, 1e8, 1e9):
                a, b = _interp(cl["f"], cl["mag_db"], fq), _mag_db(f, H, fq)
                if a is not None and b is not None:
                    R("闭环 H(s)", f"|Hcl| @ {eng(fq, 'Hz')}", a, b, "dB")
        n_inv = (info.get("inv_node") or "").lower()
        n_non = (info.get("noninv_node") or "").lower()
        st0 = (sp.stb or {}).get("data") or {}
        if "loopGain" in st0 and (sp.stb or {}).get("freq") is not None:
            # 闭环导出：开环增益 = 环路增益 / β（从反相端看的增益，与引擎的 A(s) 是同一个量）。
            # 不能用 v(out)/(v⁺ − v⁻) 反推——闭环时 v⁺ − v⁻ 是误差电压，里面混着共模增益的贡献。
            fs = np.asarray(sp.stb["freq"], float)
            A = np.asarray(st0["loopGain"], complex) / (float(info.get("beta") or 1.0) or 1.0)
            R("开环 A(s)", "|A| DC", float(bod["mag_db"][0]), _mag_db(fs, A, float(fs[0])), "dB")
            for fq in (1e3, 1e4, 1e5, 1e6, 1e7, 1e8):
                a, b = _interp(bod["f"], bod["mag_db"], fq), _mag_db(fs, A, fq)
                if a is not None and b is not None:
                    R("开环 A(s)", f"|A| @ {eng(fq, 'Hz')}", a, b, "dB")
            R("开环 A(s)", "GBW（|A| = 1）", res.metrics.get("gbw_hz"), _first_cross(fs, np.abs(A)), "Hz")
            lp0 = res.loop or {}
            if lp0.get("f_ug_hz"):
                ph_s = _interp(fs, np.degrees(np.unwrap(np.angle(A))), lp0["f_ug_hz"])
                if ph_s is not None:                                     # Spectre 的 loopGain 与引擎的 T 反号
                    R("开环 A(s)", f"∠A @ {eng(lp0['f_ug_hz'], 'Hz')}", _interp(bod["f"], bod["phase"], lp0["f_ug_hz"]),
                      (ph_s + 360.0) % 360.0 - 180.0, "°")
        elif not info.get("closed"):
            Vd = np.ones_like(f)                                             # 开环导出：驱动就是差分输入
            if n_inv in nodes and n_non in nodes:
                Vd = nodes[n_non] - nodes[n_inv]
            if np.all(np.abs(Vd) > 1e-12):
                A = H / Vd
                R("开环 A(s)", "|A| DC", float(bod["mag_db"][0]), _mag_db(f, A, float(f[0])), "dB")
                for fq in (1e3, 1e4, 1e5, 1e6, 1e7, 1e8):
                    a, b = _interp(bod["f"], bod["mag_db"], fq), _mag_db(f, A, fq)
                    if a is not None and b is not None:
                        R("开环 A(s)", f"|A| @ {eng(fq, 'Hz')}", a, b, "dB")
                R("开环 A(s)", "GBW（|A| = 1）", res.metrics.get("gbw_hz"), _first_cross(f, np.abs(A)), "Hz")
    # ---- 环路
    st = sp.stb or {}
    mg = info.get("margin") or {}
    lp = res.loop or {}
    if st.get("freq") is not None and "loopGain" in (st.get("data") or {}):
        fs, T = np.asarray(st["freq"], float), np.asarray(st["data"]["loopGain"])
        lcur = res.curves.get("loop")
        if lcur and T.size > 2:
            R("环路", "|T| DC", float(lcur["mag_db"][0]), _mag_db(fs, T, float(fs[0])), "dB")
            for k in (0.1, 1.0, 10.0):
                fq = (lp.get("f_ug_hz") or 0) * k
                if fs[0] < fq < fs[-1]:
                    a, b = _interp(lcur["f"], lcur["mag_db"], fq), _mag_db(fs, T, fq)
                    if a is not None and b is not None:
                        R("环路", f"|T| @ {eng(fq, 'Hz')}", a, b, "dB")
        pm_s, gm_s = _scalar(mg.get("phaseMargin")), _scalar(mg.get("gainMargin"))
        R("环路", "相位裕度", lp.get("pm_deg"), pm_s, "°")
        R("环路", "增益裕度", lp.get("gm_db"), gm_s, "dB")
        R("环路", "穿越频率", lp.get("f_ug_hz"), _scalar(mg.get("phaseMarginFreq")), "Hz")
    # ---- 噪声（引擎的闭环输出噪声 = 同一组噪声源注入闭环电路；Spectre 的 in/out 都是 V/√Hz）
    nz = sp.noise or {}
    if nz.get("freq") is not None and res.curves.get("noise"):
        fn, data = np.asarray(nz["freq"], float), nz.get("data") or {}
        enc, fen = res.curves["noise"]["en_nv"], res.curves["noise"]["f"]
        cn = res.curves.get("cl_noise")
        for fq in (1e3, 1e4, 1e5, 1e6, 1e7):
            if fn[0] < fq < fn[-1]:
                e_in, s_in = _interp(fen, enc, fq), _interp(fn, data.get("in", np.zeros_like(fn)), fq)
                if e_in is not None and s_in is not None:
                    R("噪声", f"输入等效（开环参考）@ {eng(fq, 'Hz')}", e_in, s_in * 1e9, "nV/√Hz")
                o_sp = _interp(fn, data.get("out", np.zeros_like(fn)), fq)
                if cn and o_sp is not None:
                    R("噪声", f"闭环输出 @ {eng(fq, 'Hz')}", _interp(cn["f"], cn["so_nv2"], fq), o_sp * 1e9, "nV/√Hz")
                    e_cl = _interp(cn["f"], cn["en_nv"], fq)
                    if e_cl is not None and s_in is not None:
                        R("噪声", f"闭环输入等效 @ {eng(fq, 'Hz')}", e_cl, s_in * 1e9, "nV/√Hz")
        if cn and "out" in data:
            lo, hi = max(fn[0], cn["f"][0]), min(fn[-1], cn["f"][-1])     # 只在两边都有的频带里积分
            me, ms = (cn["f"] >= lo) & (cn["f"] <= hi), (fn >= lo) & (fn <= hi)
            rms_e = math.sqrt(float(np.trapz((cn["so_nv2"][me] * 1e-9) ** 2, cn["f"][me])))
            rms_s = math.sqrt(float(np.trapz(data["out"][ms] ** 2, fn[ms])))
            R("噪声", f"闭环输出 RMS（{eng(lo, 'Hz')}–{eng(hi, 'Hz')}）", rms_e * 1e6, rms_s * 1e6, "µV")
    # ---- 阶跃
    tr = sp.tran or {}
    if tr.get("time") is not None and res.curves.get("step") and out in {k.lower() for k in tr.get("nodes", {})}:
        t_s = np.asarray(tr["time"], float)
        y_s = np.real(np.asarray(next(v for k, v in tr["nodes"].items() if k.lower() == out), float))
        amp = float(info.get("tran_amp") or 1e-3)                  # 归一化成单位阶跃再比
        y_s = (y_s - y_s[0]) / amp
        k0 = int(np.argmax(np.abs(y_s) > 0.01))                    # 阶跃开始的时刻（Spectre 里延迟了 1 ns）：时间从这儿起算
        e = _step_stats(res.curves["step"]["t"], res.curves["step"]["y"])
        s = _step_stats(t_s[k0:] - t_s[k0], y_s[k0:])
        R("阶跃", "终值", e["final"], s["final"], "V/V")
        for k, u in (("rise", "s"), ("overshoot", "%"), ("settle", "s")):
            scale = 1e9 if u == "s" else 1.0
            R("阶跃", {"rise": "上升时间 10–90%", "overshoot": "过冲", "settle": "建立时间 2%"}[k],
              e[k] * scale if e[k] is not None else None, s[k] * scale if s[k] is not None else None, "ns" if u == "s" else u)
    return rows


def _scalar(v):
    if v is None:
        return None
    a = np.asarray(v, float).ravel()
    return float(a[0]) if a.size and np.isfinite(a[0]) else None


def _first_cross(f, mag) -> float | None:
    f, mag = np.asarray(f, float), np.asarray(mag, float)
    idx = np.nonzero((mag[:-1] >= 1.0) & (mag[1:] < 1.0))[0]
    if not idx.size:
        return None
    i = idx[0]
    x0, x1 = math.log10(mag[i]), math.log10(max(mag[i + 1], 1e-300))
    return 10.0 ** (math.log10(f[i]) + (0.0 - x0) / (x1 - x0) * (math.log10(f[i + 1]) - math.log10(f[i])))


def text(rows: list, title: str = "") -> str:
    """对照表（文字）。每组末尾给出该组的最大相对误差。"""
    out = [f"【{title or '引擎 vs Spectre'}】　{'项目':<30}{'引擎':>14}{'Spectre':>14}{'单位':<8}{'相对误差':>9}"]
    last, worst = None, (0.0, "")

    def _flush():
        if last is not None:
            out.append(f"    ↳ {last} 最大相对误差 {worst[0] * 100:.2f}%（{worst[1]}）")

    for r in rows:
        if r.group != last:
            _flush()
            last, worst = r.group, (0.0, "")
            out.append(f"  [{r.group}]")
        e = r.err
        if e is not None and e > worst[0]:
            worst = (e, r.item)
        out.append(f"    {r.item:<32}{_f(r.engine):>14}{_f(r.spectre):>14}{r.unit:<8}" + (f"{e * 100:8.2f}%" if e is not None else "        —"))
    _flush()
    return "\n".join(out)
