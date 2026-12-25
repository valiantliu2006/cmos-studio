"""智能展示面板：把 out/cmoslab 里的结果（分析 / 调参 / 扫描 / 灵敏度 / Spectre 对照）渲染成自包含的 HTML。

同一份正文有两种外壳：
* 独立页面：``<html data-zcode-design>``，内联样式与脚本，file:// 直接打开；
* 聊天内嵌片段：只有片段，颜色映射到宿主主题变量，由助手用 ``::visualize{"path": …}`` 引用。

面板上有电路图（自动布局）、关键指标、器件工作点表、零极点、波特图、环路、阶跃、噪声，以及调参轨迹 / 扫描 / 灵敏度。
参数表里每个可调量都能改：提交后生成一条“按这些数值重新分析”的请求（内嵌时直接发给助手，独立页面时复制给助手）。
所有数字都来自引擎结果文件，面板自己不做电路计算。
"""
from __future__ import annotations

import glob
import html
import json
import math
import os
import time

from . import api
from . import metrics as MT
from .units import eng

KIND_CN = {"analysis": "电路分析", "optimize": "迭代调参", "sweep": "扫描", "sweep2": "二维扫描",
           "sensitivity": "偏置 ↔ 小信号灵敏度", "spectre": "Spectre 复核"}
FILES = {"analysis": "analysis.json", "optimize": "optimize.json", "sweep": "sweep.json", "sweep2": "sweep2.json",
         "sensitivity": "sensitivity.json"}
SWEEP_METRICS = ("gain_db", "gbw_hz", "pm_deg", "gm_db", "power_uw", "margin_min_mv", "swing_v", "en_1k_nv", "cl_overshoot_pct")
TWO_PI = 2.0 * math.pi


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def E(v, unit: str = "") -> str:
    return eng(v, unit) if isinstance(v, (int, float)) and not isinstance(v, bool) else "—"


def F(v, nd: int = 3) -> str:
    """普通数（V、dB、°……）。"""
    return "—" if v is None or not math.isfinite(v) else f"{v:.{nd}f}"


def M(name: str, v) -> str:
    """按指标名的单位后缀格式化。"""
    return MT._fmt(name, v) if v is not None else "—"


# ---------------------------------------------------------------- 读结果
def load(source: str = "latest", out_dir: str | None = None) -> dict:
    """找主结果（``source``：latest / 结果种类 / 结果 json 的路径）；再找最近一次分析或调参结果取电路图和曲线。"""
    d = out_dir or api.out_dir()
    cands = []
    for kind, fn in FILES.items():
        p = os.path.join(d, fn)
        if os.path.isfile(p):
            cands.append((os.path.getmtime(p), kind, p))
    specs = sorted(glob.glob(os.path.join(d, "spec_*_compare.json")), key=os.path.getmtime)
    if specs:
        cands.append((os.path.getmtime(specs[-1]), "spectre", specs[-1]))
    if not cands:
        raise FileNotFoundError(f"{d} 里还没有结果：先运行 cmos_analyze / cmos_optimize / cmos_sweep")
    cands.sort()
    pick = {c[1]: c for c in cands}
    if not source or source == "latest":
        kind, path = cands[-1][1], cands[-1][2]
    elif source in pick:
        kind, path = pick[source][1], pick[source][2]
    elif os.path.isfile(source):
        path, kind = source, None
    else:
        raise FileNotFoundError(f"没有结果 {source!r}；可选：latest、" + "、".join(pick))
    with open(path, encoding="utf-8") as f:
        prim = json.load(f)
    if kind is None:
        kind = "spectre" if "worst" in prim else "optimize" if "trace" in prim else "analysis" if "metrics" in prim else "sweep"

    def read(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)

    if kind in ("analysis", "optimize"):
        base = prim["analysis"] if kind == "optimize" else prim
        meta, circuit = prim.get("meta") or {}, prim.get("circuit")
    else:
        base, meta, circuit = None, {}, None
        for _, k, p in sorted(cands, reverse=True):
            if k in ("analysis", "optimize"):
                b = read(p)
                base, meta, circuit = (b["analysis"] if k == "optimize" else b), (b.get("meta") or {}), b.get("circuit")
                break
    return {"kind": kind, "prim": prim, "base": base, "meta": meta, "circuit": circuit, "dir": d, "path": path}


# ---------------------------------------------------------------- 图（SVG）
def _decimate(xs, n: int = 220):
    if len(xs) <= n:
        return list(range(len(xs)))
    step = (len(xs) - 1) / (n - 1)
    return [int(round(i * step)) for i in range(n)]


def _ticks_log(lo, hi, maxn=7):
    e0 = math.ceil(math.log10(lo) - 1e-9)
    e1 = math.floor(math.log10(hi) + 1e-9)
    step = 1
    while (e1 - e0) // step + 1 > maxn:
        step += 1
    return [10.0 ** e for e in range(e0, e1 + 1, step)]


def _ticks_lin(lo, hi, n=5):
    span = hi - lo
    if not span > 0:
        return [lo]
    raw = span / n
    mag = 10.0 ** math.floor(math.log10(raw))
    step = next((m * mag for m in (1, 2, 2.5, 5, 10) if raw <= m * mag), 10 * mag)
    t = math.ceil(lo / step - 1e-9) * step
    out = []
    while t <= hi + 1e-9 * step and len(out) < 40:
        out.append(t)
        t += step
    return out


def _tl(v) -> str:
    a = abs(v)
    return eng(v) if (a >= 1e4 or a < 1e-3) else "%g" % round(v, 4)


def chart(w, series, *, xlog=False, ylog=False, xr=None, yr=None, xlabel="", ylabel="", label="", h=None, refs=()):
    """一个笛卡尔图。``series`` = [(名字, 颜色序号 1–6, xs, ys)]；``refs`` 里 {"y": 值, "label": 文字} 画水平参考线。"""
    narrow = w < 520
    L, R, T, B = (50, 10, 24, 42) if narrow else (64, 16, 26, 50)
    H = h or (220 if narrow else 260)
    pw, ph = w - L - R, H - T - B
    pts = []
    for name, ci, xs, ys in series:
        xs, ys = list(xs), list(ys)
        pp = [(float(xs[i]), float(ys[i])) for i in _decimate(xs)]
        pp = [(x, y) for x, y in pp if math.isfinite(x) and math.isfinite(y) and (not xlog or x > 0) and (not ylog or y > 0)]
        pts.append((name, ci, pp))
    xa = [p[0] for s in pts for p in s[2]]
    ya = [p[1] for s in pts for p in s[2]]
    if not xa:
        return '<p class="c-note">没有数据</p>'
    x0, x1 = (min(xa), max(xa)) if xr is None else (float(xr[0]), float(xr[1]))
    if yr is None:
        if ylog:
            y0, y1 = min(ya) / 2.5, max(ya) * 2.5
        else:
            y0, y1 = min(ya), max(ya)
            if y1 - y0 < 1e-12:
                y1 = y0 + 1.0
            pad = 0.08 * (y1 - y0)
            y0, y1 = y0 - pad, y1 + pad
    else:
        y0, y1 = float(yr[0]), float(yr[1])
    if xlog:
        if x1 <= x0:
            x1 = x0 * 10.0
    elif x1 <= x0:
        x1 = x0 + 1.0
    if y1 <= y0:
        y1 = y0 + 1.0
    lx0, lx1 = (math.log10(x0), math.log10(x1)) if xlog else (0.0, 1.0)
    ly0, ly1 = (math.log10(y0), math.log10(y1)) if ylog else (0.0, 1.0)

    def tx(v):
        return L + ((math.log10(v) - lx0) / (lx1 - lx0) if xlog else (v - x0) / (x1 - x0)) * pw

    def ty(v):
        return T + ph - ((math.log10(v) - ly0) / (ly1 - ly0) if ylog else (v - y0) / (y1 - y0)) * ph

    xt = _ticks_log(x0, x1, 5 if narrow else 9) if xlog else _ticks_lin(x0, x1, 4 if narrow else 7)
    yt = _ticks_log(y0, y1, 5) if ylog else _ticks_lin(y0, y1, 5 if narrow else 6)
    o = [f'<svg class="chart" viewBox="0 0 {w} {H}" role="img" aria-label="{esc(label)}"><title>{esc(label)}</title>',
         f'<rect class="frame" data-chart-frame x="{L}" y="{T}" width="{pw:.1f}" height="{ph:.1f}"/>']
    for v in xt:
        X = tx(v)
        o.append(f'<line class="grid" x1="{X:.1f}" y1="{T}" x2="{X:.1f}" y2="{T + ph:.1f}"/>')
        o.append(f'<text class="lab" x="{X:.1f}" y="{T + ph + 16}" text-anchor="middle">{_tl(v)}</text>')
    for v in yt:
        Y = ty(v)
        o.append(f'<line class="grid" x1="{L}" y1="{Y:.1f}" x2="{L + pw:.1f}" y2="{Y:.1f}"/>')
        o.append(f'<text class="lab" x="{L - 8}" y="{Y + 4:.1f}" text-anchor="end">{_tl(v)}</text>')
    for r in refs:
        if "y" in r:
            Y = ty(r["y"])
            o.append(f'<line class="ref" x1="{L}" y1="{Y:.1f}" x2="{L + pw:.1f}" y2="{Y:.1f}"/>')
            if r.get("label"):
                o.append(f'<text class="lab" x="{L + pw - 4:.1f}" y="{Y - 4:.1f}" text-anchor="end">{esc(r["label"])}</text>')
        if "x" in r:
            X = tx(r["x"])
            o.append(f'<line class="ref" x1="{X:.1f}" y1="{T}" x2="{X:.1f}" y2="{T + ph:.1f}"/>')
            if r.get("label"):
                o.append(f'<text class="lab" x="{X + 4:.1f}" y="{T + 12}" text-anchor="start">{esc(r["label"])}</text>')
    for name, ci, pp in pts:
        if not pp:
            continue
        o.append('<path class="s%d" d="%s"><title>%s</title></path>'
                 % (ci, "M" + " L".join(f"{tx(x):.1f} {ty(y):.1f}" for x, y in pp), esc(name)))
        if len(pp) <= 26:
            o.append("".join(f'<circle class="m{ci}" cx="{tx(x):.1f}" cy="{ty(y):.1f}" r="2.6"/>' for x, y in pp))
    o.append(f'<text class="axis-title" data-axis="x" x="{L + pw / 2:.1f}" y="{H - 6}" text-anchor="middle">{esc(xlabel)}</text>')
    if ylabel:
        o.append(f'<text class="axis-title" data-axis="y" x="{L - 8}" y="{T - 10}" text-anchor="end">{esc(ylabel)}</text>')
    o.append("</svg>")
    return "".join(o)


def pz_chart(w, poles, zeros, f0=1e3):
    """零极点图：实部、虚部都是带符号的对数坐标（1 kHz 以下按线性），跨越几个十倍程都能看清。"""
    narrow = w < 520
    L, R, T, B = (50, 10, 24, 42) if narrow else (64, 16, 26, 50)
    H = 230 if narrow else 300
    pw, ph = w - L - R, H - T - B

    def sl(v):
        return math.copysign(math.log10(1.0 + abs(v) / f0), v) if v else 0.0

    items = [("p", i, p["real"] / TWO_PI, p["imag"] / TWO_PI) for i, p in enumerate(poles)] + \
            [("z", i, z["real"] / TWO_PI, z["imag"] / TWO_PI) for i, z in enumerate(zeros)]
    if not items:
        return ""
    m = max(abs(sl(v)) for it in items for v in it[2:]) * 1.18 + 1e-9
    sc = min(pw, ph) / (2 * m)
    cx, cy = L + pw / 2, T + ph / 2
    o = [f'<svg class="chart" viewBox="0 0 {w} {H}" role="img" aria-label="零极点图（横轴实部、纵轴虚部，带符号对数坐标）">'
         f'<title>零极点图</title><rect class="frame" data-chart-frame x="{L}" y="{T}" width="{pw:.1f}" height="{ph:.1f}"/>']
    k = 4
    while f0 * (10.0 ** k - 1) < m * 1e3 * 1.5 and k < 15:
        for s in (-1, 1):
            v = s * f0 * (10.0 ** k - 1)
            X, Y = cx + sl(v) * sc, cy + sl(v) * sc
            if L < X < L + pw:
                o.append(f'<line class="grid" x1="{X:.1f}" y1="{T}" x2="{X:.1f}" y2="{T + ph:.1f}"/>')
                o.append(f'<text class="lab" x="{X:.1f}" y="{T + ph + 16}" text-anchor="middle">{("-" if s < 0 else "")}{eng(abs(v))}</text>')
            if T < Y < T + ph:
                o.append(f'<line class="grid" x1="{L}" y1="{Y:.1f}" x2="{L + pw:.1f}" y2="{Y:.1f}"/>')
                o.append(f'<text class="lab" x="{L - 8}" y="{Y + 4:.1f}" text-anchor="end">{("-" if s < 0 else "")}{eng(abs(v))}</text>')
        k += 1
    o.append(f'<line class="ref" x1="{L}" y1="{cy:.1f}" x2="{L + pw:.1f}" y2="{cy:.1f}"/>')
    o.append(f'<line class="ref" x1="{cx:.1f}" y1="{T}" x2="{cx:.1f}" y2="{T + ph:.1f}"/>')
    o.append(f'<text class="lab" x="{L + 8}" y="{T + 14}">左半平面（稳定）</text>')
    o.append(f'<text class="lab" x="{L + pw - 8}" y="{T + 14}" text-anchor="end">右半平面</text>')
    for kind, i, re, im in items:
        X, Y = cx + sl(re) * sc, cy - sl(im) * sc
        if kind == "p":
            o.append(f'<path class="sym" d="M{X - 5:.1f} {Y - 5:.1f} L{X + 5:.1f} {Y + 5:.1f} M{X - 5:.1f} {Y + 5:.1f} L{X + 5:.1f} {Y - 5:.1f}">'
                     f'<title>极点 p{i + 1}</title></path>')
            if i < 3:
                o.append(f'<text class="lab" x="{X + 8:.1f}" y="{Y - 6:.1f}">p{i + 1}</text>')
        else:
            o.append(f'<circle class="sym" cx="{X:.1f}" cy="{Y:.1f}" r="4.5"><title>零点 z{i + 1}</title></circle>')
            if i < 2:
                o.append(f'<text class="lab" x="{X + 8:.1f}" y="{Y - 6:.1f}">z{i + 1}</text>')
    o.append(f'<text class="axis-title" data-axis="x" x="{L + pw / 2:.1f}" y="{H - 6}" text-anchor="middle">实部 (Hz)</text>')
    o.append(f'<text class="axis-title" data-axis="y" x="{L - 8}" y="{T - 10}" text-anchor="end">虚部 (Hz)</text></svg>')
    return "".join(o)


def heat(w, x, y, z, ok, xlabel, ylabel):
    """二维扫描的热力网格。"""
    n1, n2 = len(x), len(y)
    cell, L, T = 36, 92, 18
    pw, ph = max(n1, 1) * cell, max(n2, 1) * cell
    W, H = max(w, L + pw + 16), T + ph + 66
    vals = [z[i][j] for i in range(n1) for j in range(n2) if ok[i][j] and z[i][j] is not None]
    lo, hi = (min(vals), max(vals)) if vals else (0.0, 1.0)
    o = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="{esc(xlabel)} 与 {esc(ylabel)} 的二维扫描热力图">'
         f'<title>二维扫描</title>']
    for i in range(n1):
        for j in range(n2):
            X, Y = L + i * cell, T + j * cell
            good = ok[i][j] and z[i][j] is not None
            if good:
                fr = (z[i][j] - lo) / (hi - lo) if hi > lo else 0.5
                o.append(f'<rect x="{X + 1:.1f}" y="{Y + 1:.1f}" width="{cell - 2}" height="{cell - 2}" fill="var(--cml-s1)" '
                         f'fill-opacity="{0.10 + 0.85 * fr:.2f}"/>')
                o.append(f'<text class="{"onfill" if fr > 0.55 else ""}" x="{X + cell / 2:.1f}" y="{Y + cell / 2 + 4:.1f}" '
                         f'text-anchor="middle">{"%.3g" % z[i][j]}</text>')
            else:
                o.append(f'<rect class="fail" x="{X + 1:.1f}" y="{Y + 1:.1f}" width="{cell - 2}" height="{cell - 2}"/>')
        o.append(f'<text class="lab" x="{L + i * cell + cell / 2:.1f}" y="{T + ph + 16}" text-anchor="middle">{eng(x[i])}</text>')
    for j in range(n2):
        o.append(f'<text class="lab" x="{L - 8}" y="{T + j * cell + cell / 2 + 4:.1f}" text-anchor="end">{eng(y[j])}</text>')
    o.append(f'<text class="axis-title" data-axis="x" x="{L + pw / 2:.1f}" y="{H - 6}" text-anchor="middle">{esc(xlabel)}（横轴）</text>')
    o.append(f'<text class="axis-title" data-axis="y" x="{L - 8}" y="{T - 6}" text-anchor="end">{esc(ylabel)}（纵轴）</text></svg>')
    return "".join(o)


def _strip(u, feas, nominal=None):
    """粗扫描的一维分布条：上一行可行点、下一行不可行点。"""
    o = [f'<svg class="chart strip" viewBox="0 0 300 36" role="img" aria-label="粗扫描分布">'
         f'<line class="ref" x1="84" y1="12" x2="290" y2="12"/><line class="ref" x1="84" y1="27" x2="290" y2="27"/>']
    for ui, f in zip(u, feas):
        o.append(f'<circle class="{"m1" if f else "m4"}" cx="{84 + 206 * ui:.1f}" cy="{12 if f else 27}" r="2.4"/>')
    if nominal is not None:
        o.append(f'<circle class="ring" cx="{84 + 206 * nominal:.1f}" cy="{12 if feas[nominal_idx(u, nominal)] else 27}" r="5"/>')
    o.append("</svg>")
    return "".join(o)


def nominal_idx(u, _):
    return len(u) - 1


def range_bar(lo, hi, log, before, after):
    """调参前后的值在允许范围里的位置。"""
    def p(v):
        if v is None:
            return None
        return (math.log(max(v, 1e-300) / lo) / math.log(hi / lo) if log else (v - lo) / (hi - lo)) if hi > lo else 0.5
    a, b = p(after), p(before)
    o = [f'<svg class="chart rbar" viewBox="0 0 150 16" role="img" aria-label="调参前后在范围里的位置"><line class="ref" x1="4" y1="8" x2="146" y2="8"/>']
    if b is not None and 0 <= b <= 1:
        o.append(f'<circle class="ring" cx="{4 + 142 * b:.1f}" cy="8" r="4.5"/>')
    if a is not None:
        a = min(max(a, 0.0), 1.0)
        o.append(f'<circle class="m1" cx="{4 + 142 * a:.1f}" cy="8" r="5"/>')
    o.append("</svg>")
    return "".join(o)


# ---------------------------------------------------------------- 电路图
class _Sch:
    """按 (a, b) 画图的薄封装：横版 a 是横坐标；竖版（窄屏）把 a、b 对调，信号从上往下流。"""

    def __init__(self, tall: bool):
        self.tall, self.o = tall, []

    def X(self, a, b):
        return b if self.tall else a

    def Y(self, a, b):
        return a if self.tall else b

    def line(self, a1, b1, a2, b2, cls="wire"):
        self.o.append(f'<line class="{cls}" x1="{self.X(a1, b1):.1f}" y1="{self.Y(a1, b1):.1f}" '
                      f'x2="{self.X(a2, b2):.1f}" y2="{self.Y(a2, b2):.1f}"/>')

    def poly(self, pts, cls="wire"):
        self.o.append('<polyline class="%s" points="%s"/>' % (cls, " ".join(f"{self.X(a, b):.1f},{self.Y(a, b):.1f}" for a, b in pts)))

    def circle(self, a, b, r, cls="sym"):
        self.o.append(f'<circle class="{cls}" cx="{self.X(a, b):.1f}" cy="{self.Y(a, b):.1f}" r="{r}"/>')

    def rect(self, a, b, da, db, cls="sym"):
        x, y = self.X(a - da, b - db), self.Y(a - da, b - db)
        w_, h_ = (2 * db, 2 * da) if self.tall else (2 * da, 2 * db)
        self.o.append(f'<rect class="{cls}" x="{x:.1f}" y="{y:.1f}" width="{w_:.1f}" height="{h_:.1f}"/>')

    def arrow(self, a, b, da, db):
        """尖端在 (a, b)、指向 (da, db) 的小箭头。"""
        pa, pb = -db, da
        for s in (-1, 1):
            self.line(a - 4 * da + 3 * s * pa, b - 4 * db + 3 * s * pb, a, b, "sym")

    def label(self, a, b, text, where, d=0.0, cls="sym-t"):
        t = self.tall
        if where == "left":
            x, y, an = (b - d, a, "end") if t else (a - d, b, "end")
        elif where == "right":
            x, y, an = (b + d, a, "start") if t else (a + d, b, "start")
        elif where == "above":
            x, y, an = (b, a - d, "middle") if t else (a, b - d, "middle")
        else:
            x, y, an = (b, a + d, "middle") if t else (a, b + d, "middle")
        self.o.append(f'<text class="{cls}" x="{x:.1f}" y="{y + 4:.1f}" text-anchor="{an}">{esc(text)}</text>')


def schematic(circ, nodes, tall=False) -> str:
    """电路图（自动布局）：信号从左到右（竖版从上到下）按级排，电源在上、地在下，节点线的高度按直流电压排。"""
    moses, elems = circ["moses"], circ["elems"]
    outs = [o.lower() for o in circ.get("outs") or []]
    G = "0"
    v = {k.lower(): float(x) for k, x in (nodes or {}).items()}
    vs = [e for e in elems if e["kind"] == "V"]
    vdd = None
    if vs:
        top_src = max(vs, key=lambda e: abs(e["dc"]))
        if abs(top_src["dc"]) >= 0.8 * circ.get("vdd", 1.8):
            vdd = top_src["a"] if top_src["a"] != G else top_src["b"]
    nets = sorted(({n for m in moses for n in (m["d"], m["g"], m["s"], m["b"])} |
                    {n for e in elems for n in (e["a"], e["b"])}) - {G})
    order = sorted([n for n in nets if n != vdd], key=lambda n: (-v.get(n, 0.0), n))
    top, pb = (34.0, 24.0) if vdd else (26.0, 24.0)
    if not tall:
        pb = 30.0
    brow = {vdd: top} if vdd else {}
    brow.update({n: top + 50.0 + i * pb for i, n in enumerate(order)})
    bgnd = top + 50.0 + len(order) * pb + 14.0
    brow[G] = bgnd

    # 级数：电源 / 输入 / 偏置源驱动的网络是 0 级，沿“栅极 → 沟道”往后推；离输出的沟道跳数把输出级排到最右
    src_nets = {n for e in vs for n in (e["a"], e["b"]) if n != G}
    lvl = {n: 0 for n in src_nets}
    for _ in range(80):
        changed = False
        for m in moses:
            lg = lvl.get(m["g"])
            if lg is None:
                continue
            for n in (m["d"], m["s"]):
                if lvl.get(n, -1) < lg + 1:
                    lvl[n], changed = lg + 1, True
        if not changed:
            break
    dist = {o: 0 for o in outs if o != G}
    q = list(dist)
    while q:
        n = q.pop()
        for m in moses:
            for a_, b_ in ((m["d"], m["s"]), (m["s"], m["d"])):
                if a_ == n and b_ != G and b_ not in dist:
                    dist[b_], q = dist[n] + 1, q + [b_]
    lmax = max([lvl.get(m["g"], 0) + 1 for m in moses] or [1])
    cols = {}
    for m in moses:
        d_ = [dist[n] for n in (m["d"], m["s"]) if n in dist]
        c = max(lvl.get(m["g"], 0) + 1, lmax - min(d_)) if d_ else lvl.get(m["g"], 0) + 1
        cols.setdefault(c, []).append(m)
    pas = [e for e in elems if e["kind"] in ("R", "C", "L", "I", "V")]
    xpos = {}
    left = [e for e in pas if e["kind"] == "V"]
    for i, e in enumerate(left):
        xpos[e["name"]] = 72.0 + 50.0 * i
    a = (72.0 + 50.0 * max(len(left) - 1, 0) + 70.0) if left else 116.0
    pos = {}
    for c in sorted(cols):
        for m in sorted(cols[c], key=lambda m: (-max(v.get(m["d"], 0.0), v.get(m["s"], 0.0)), m["name"])):
            pos[m["name"]] = a
            a += 88.0
        a += 46.0
    aend = a

    anch = {n: [] for n in nets}

    def _anch(n, x):
        if n in anch:
            anch[n].append(x)

    for m in moses:
        for n in (m["d"], m["s"]):
            _anch(n, pos[m["name"]])
        _anch(m["g"], pos[m["name"]] - 18.0)

    def base_an(e):
        A, Bb = anch.get(e["a"], []), anch.get(e["b"], [])
        if A and Bb:
            return A if len(A) <= len(Bb) else Bb
        return A or Bb

    tmp = []
    for e in pas:
        if e["kind"] == "V":
            continue
        an = base_an(e)
        tmp.append((max(an) + 36.0 if an else aend + 20.0, e))
    prev = -1e9
    for x0, e in sorted(tmp, key=lambda t: (t[0], t[1]["name"])):
        xpos[e["name"]] = max(x0, prev + 44.0)
        prev = xpos[e["name"]]

    span, conn = {}, {n: 0 for n in nets}

    def add(n, x):
        lo, hi = span.get(n, (x, x))
        span[n] = (min(lo, x), max(hi, x))

    for m in moses:
        for n in (m["d"], m["s"]):
            add(n, pos[m["name"]])
            conn[n] = conn.get(n, 0) + 1
        conn[m["g"]] = conn.get(m["g"], 0) + 1
    for e in pas:
        if e["name"] in xpos:
            add(e["a"], xpos[e["name"]])
            add(e["b"], xpos[e["name"]])
            conn[e["a"]] = conn.get(e["a"], 0) + 1
            conn[e["b"]] = conn.get(e["b"], 0) + 1
    joins = []
    for m in moses:
        g, aj = m["g"], pos[m["name"]] - 18.0
        if g in span:
            lo, hi = span[g]
            joins.append((g, min(max(aj, lo), hi)))
    for g, j in joins:
        add(g, j)

    S = _Sch(tall)
    amax = max(list(xpos.values()) + list(pos.values()) + [hi for _, hi in span.values()])
    for n, (lo, hi) in span.items():
        S.line(lo, brow[n], hi, brow[n], "rail" if n in (vdd, G) else "net")
    for n, (lo, hi) in span.items():
        if conn.get(n, 0) < 3:
            continue
        for x in anch.get(n, []):
            if lo < x < hi:
                S.circle(x, brow[n], 2.6, "dot")
    in_nodes = {n.lower() for e in elems if e["name"] in (circ.get("ins") or []) for n in (e["a"], e["b"])} - {G}
    for n, (lo, hi) in span.items():
        if n == G:
            txt, cls = "GND 0 V", "net-t"
        elif n == vdd:
            txt, cls = f"VDD {E(v.get(n), 'V')}", "net-t"
        else:
            txt = n + (f" {E(v.get(n), 'V')}" if n in v else "")
            txt += "（输出）" if n in outs else ("（输入）" if n in in_nodes else "")
            cls = "out-t" if n in outs else "net-t"
        if tall:
            S.label(lo - 7.0, brow[n], txt, "above", 0.0, cls)
        else:
            S.label(lo + 4.0, brow[n] - 4.0, txt, "right", 0.0, cls)

    for m in moses:
        a_ = pos[m["name"]]
        bd, bs = brow[m["d"]], brow[m["s"]]
        bm, g, aj = (bd + bs) / 2.0, m["g"], pos[m["name"]] - 18.0
        S.poly([(a_ - 12.0, bm), (aj, bm), (aj, brow.get(g, bm)), (dict(joins).get(g, aj), brow.get(g, bm))])
        S.line(a_, bd, a_, bs)
        S.line(a_ - 6.0, bm - 9.0, a_ - 6.0, bm + 9.0, "sym")
        S.line(a_ - 6.0, bm, a_ - 12.0, bm)
        S.line(a_, bm, a_ + 7.0, bm, "sym")
        nmos = m["type"] == "nmos"
        S.arrow(a_ if nmos else a_ + 7.0, bm, -1.0 if nmos else 1.0, 0.0)
        wl = "%.3g/%.3g µm" % (m["w"] * 1e6, m["l"] * 1e6)
        if m.get("nf", 1) != 1 or m.get("m", 1) != 1:
            wl += " ×%g" % (max(m.get("nf", 1), 1.0) * max(m.get("m", 1), 1.0))
        bulk = m["b"] if m["b"] != G else "gnd"
        if tall:
            S.label(a_ - 30.0, bm, m["name"], "above")
            S.label(a_ + 11.0, bm, bulk, "below")
            S.label(a_ + 11.0, bm, wl, "below", 12.0)
        else:
            S.label(a_ - 16.0, bm, m["name"], "left")
            S.label(a_ + 9.0, bm, bulk, "right")
            S.label(a_ + 9.0, bm + 15.0, wl, "right")

    for e in pas:
        if e["name"] not in xpos or e["a"] not in brow or e["b"] not in brow:
            continue
        x = xpos[e["name"]]
        ba, bb = brow[e["a"]], brow[e["b"]]
        if ba == bb:
            continue
        mid, k = (ba + bb) / 2.0, e["kind"]
        val = {"V": lambda: E(abs(e["dc"]), "V"), "I": lambda: E(abs(e["value"]), "A"), "R": lambda: E(e["value"], "Ω"),
               "C": lambda: E(e["value"], "F"), "L": lambda: E(e["value"], "H")}[k]()
        if k in ("V", "I"):
            S.line(x, ba, x, mid - 9.0)
            S.line(x, mid + 9.0, x, bb)
            S.circle(x, mid, 9.0)
            if k == "V":
                bpos = brow[e["a"] if v.get(e["a"], 0.0) >= v.get(e["b"], 0.0) else e["b"]]
                S.label(x - 7.0, bpos - (9.0 if bpos > mid else -9.0), "+", "above")
            else:
                dirn = 1.0 if bb > ba else -1.0
                S.line(x, mid - 5.0 * dirn, x, mid + 5.0 * dirn, "sym")
                S.arrow(x, mid + 5.0 * dirn, 0.0, dirn)
        elif k == "R":
            S.line(x, ba, x, mid - 12.0)
            S.line(x, mid + 12.0, x, bb)
            S.rect(x, mid, 5.0, 12.0)
        elif k == "C":
            S.line(x, ba, x, mid - 2.5)
            S.line(x, mid + 2.5, x, bb)
            S.line(x - 7.0, mid - 2.5, x + 7.0, mid - 2.5, "sym")
            S.line(x - 7.0, mid + 2.5, x + 7.0, mid + 2.5, "sym")
        else:
            S.line(x, ba, x, mid - 13.0)
            S.line(x, mid + 13.0, x, bb)
            for t in (-8.0, 0.0, 8.0):
                S.circle(x, mid + t, 4.0)
        if e["name"] in xpos and xpos[e["name"]] < 116.0:        # 左侧的源：名字和数值叠放在左边
            if tall:
                S.label(x - 16.0, mid, e["name"], "above")
                S.label(x + 16.0, mid, val, "below")
            else:
                S.label(x - 13.0, mid - 5.0, e["name"], "left")
                S.label(x - 13.0, mid + 12.0, val, "left")
        elif tall:
            S.label(x - 16.0, mid, e["name"], "above")
            S.label(x + 16.0, mid, val, "below")
        else:
            S.label(x - 15.0, mid, e["name"], "left")
            S.label(x + 14.0, mid, val, "right")
    W, H = (bgnd + 46.0, amax + 72.0) if tall else (amax + 96.0, bgnd + 46.0)
    name = "电路图（竖版：信号从上到下）" if tall else "电路图"
    return (f'<svg class="chart sch" viewBox="0 0 {W:.0f} {H:.0f}" role="img" aria-label="{name}"><title>{name}</title>'
            + "".join(S.o) + "</svg>")


# ---------------------------------------------------------------- 正文
def _tri(fn):
    """同一个图的三种宽度（窄 / 中 / 宽），由样式按屏幕宽度决定显示哪个。"""
    return "".join(f'<div class="v{k}">{fn(wv)}</div>' for k, wv in (("sm", 340), ("md", 600), ("xl", 1040)))


def _fig(svg, cap):
    return f'<figure>{svg}<figcaption>{cap}</figcaption></figure>'


def render(doc: dict, title: str = "", fragment: bool = False, root: str = "cml") -> str:
    kind, prim, base, meta, circuit = doc["kind"], doc["prim"], doc.get("base"), doc.get("meta") or {}, doc.get("circuit")
    m = (base or {}).get("metrics") or {}
    loop, cl, sw = (base or {}).get("loop") or {}, (base or {}).get("closed") or {}, (base or {}).get("swing") or {}
    goals, cur = (base or {}).get("goals") or {}, (base or {}).get("curves") or {}
    top = ((base or {}).get("topology") or {})
    used = dict((base or {}).get("values") or {})
    if kind == "optimize":
        used.update(prim.get("all_values") or {})
    if kind in ("sweep", "sweep2"):
        used.update(prim.get("base") or {})
    if kind == "sensitivity":
        used.update(prim.get("values") or {})
    variables = []
    for v in meta.get("variables") or []:
        w = dict(v)
        w["value"] = used.get(v["name"], v["value"])
        variables.append(w)
    name = title or meta.get("title") or (base or {}).get("setup", {}).get("title") or "CMOS 面板"
    path = meta.get("path") or ""
    U = {"btn": "btn btn-primary", "note": "text-muted", "tbl": "table table-sm", "field": "form-control form-control-sm"} if fragment \
        else {"btn": "btn-primary", "note": "c-note", "tbl": "c-tbl", "field": "c-field"}
    H = []
    add = H.append

    def sec(id_, head, body, cls=""):
        add(f'<section id="{root}-{id_}"{(" class=" + chr(34) + cls + chr(34)) if cls else ""}><h2>{head}</h2>{body}</section>')

    # ---- 头部与关键指标
    co = (base or {}).get("setup", {}).get("closed_op") or {}
    meta_line = " · ".join(x for x in [KIND_CN.get(kind, kind), meta.get("process_title") or meta.get("process"),
                                       "网表 " + os.path.basename(path) if path else "", "生成于 " + meta["time"] if meta.get("time") else "",
                                       "闭环工作点（β=%g，输出 %s V）" % (co.get("beta", 1.0), F(co.get("vout"), 4)) if co else "",
                                       top.get("type_cn")] if x)
    add(f'<header class="c-head"><p class="eyebrow">CMOS Studio</p><h1>{esc(name)}</h1><p class="c-meta">{esc(meta_line)}</p></header>')
    nom = None
    if kind == "optimize" and prim.get("scan"):
        nom = prim["scan"][-1].get("metrics")
    K = []

    def kpi(label, value, sub, metric=None):
        g = goals.get(metric) if metric else None
        st = ""
        if g:
            st = "达标" if g.get("ok") else "未达标，目标 " + M(metric, g.get("target"))
        if nom and metric in nom and nom[metric] is not None:
            sub = (sub + " · " if sub else "") + "调参前 " + M(metric, nom[metric])
        K.append(f'<div class="kpi"><p class="l">{label}</p><p class="v">{value}</p>'
                 + (f'<p class="s{" warn" if g and not g.get("ok") else ""}">{esc(st)}</p>' if st else "")
                 + (f'<p class="s">{esc(sub)}</p>' if sub else "") + "</div>")

    if m:
        kpi("开环增益", M("gain_db", m.get("gain_db")), "Rout " + E(m.get("rout_ohm"), "Ω"), "gain_db")
        kpi("单位增益带宽", E(m.get("gbw_hz"), "Hz"), "p1 " + E(m.get("p1_hz"), "Hz"), "gbw_hz")
        kpi("相位裕度", F(m.get("pm_deg"), 1) + "°", "GM " + F(m.get("gm_db"), 1) + " dB", "pm_deg")
        kpi("闭环带宽", E(cl.get("bw_hz"), "Hz"), "ζ " + F(cl.get("zeta")) if cl.get("zeta") is not None else "")
        kpi("功耗", E((m.get("power_uw") or 0) * 1e-6, "W"), "电源电流 " + E((m.get("idd_ua") or 0) * 1e-6, "A"), "power_uw")
        kpi("输出摆幅", F(m.get("swing_v")) + " V", f"{F(m.get('vout_lo_v'))} – {F(m.get('vout_hi_v'))} V", "swing_v")
        kpi("噪声 @1 kHz", E((m.get("en_1k_nv") or 0) * 1e-9, "V/√Hz"), "拐点 " + E(m.get("flicker_hz"), "Hz"))
        kpi("最小饱和余量", F(m.get("margin_min_mv"), 0) + " mV", "过驱动 " + F(m.get("vov_min_mv"), 0) + " – " + F(m.get("vov_max_mv"), 0) + " mV", "margin_min_mv")
    add('<div class="kpis" aria-label="关键指标">' + "".join(K) + "</div>")

    # ---- 电路图
    if circuit and (base or {}).get("nodes"):
        body = (f'<div class="sch-wide">{schematic(circuit, base["nodes"], tall=False)}</div>'
                f'<div class="sch-tall">{schematic(circuit, base["nodes"], tall=True)}</div>'
                f'<p class="{U["note"]}">箭头指向沟道的是 NMOS、离开沟道的是 PMOS；管子旁边标的是衬底接的网络。'
                f'连线粗细不代表实际尺寸，器件大小见下表。</p>')
        sec("sch", "电路图", body)
    elif circuit:
        sec("sch", "电路图", f'<p class="{U["note"]}">这次结果里没有直流工作点，画不了电路图；重新运行 cmos_analyze 即可。</p>')

    # ---- 器件工作点
    devs = (base or {}).get("devices") or []
    if devs:
        rows = []
        for x in devs:
            bad = x["region"] == "triode" or (x["region"] != "cutoff" and x["sat_margin_mv"] < 0)
            wl = "%.3g/%.3g" % (x["w"] * 1e6, x["l"] * 1e6)
            rcls = ' class="bad"' if bad else ""
            rows.append(f'<tr{rcls}><td>{esc(x["name"])}</td><td>{"PMOS" if x["type"] == "pmos" else "NMOS"}</td>'
                        f'<td>{esc(x["region_cn"])}{"（未饱和）" if bad else ""}</td><td>{wl}</td><td>{F(x["vgs"])}</td><td>{F(x["vds"])}</td>'
                        f'<td>{F(x["vov"])}</td><td>{E(x["id"], "A")}</td><td>{E(x["gm"], "S")}</td><td>{E(x["gds"], "S")}</td>'
                        f'<td>{E(x["ro"], "Ω")}</td><td>{E(x["cgs"] * 1e15, "fF")}</td><td>{E(x["cgd"] * 1e15, "fF")}</td>'
                        f'<td>{F(x["sat_margin_mv"], 0)}</td></tr>')
        hand = top.get("hand") or {}
        cap = "小信号参数都在上面的闭环工作点上取。" + ("　手算（长沟道近似）：A0 %.1f dB，p1 %s，GBW %s，p2 %s，PM ≈ %.0f°"
             % (hand["a0_db"], E(hand.get("p1_hz"), "Hz"), E(hand.get("gbw_hz"), "Hz"), E(hand.get("p2_hz"), "Hz"), hand["pm_deg"])
             if hand.get("a0_db") is not None and hand.get("pm_deg") is not None else "")
        sec("dev", "器件工作点", f'<div class="tw"><table class="{U["tbl"]}"><caption class="{U["note"]}">W/L 单位 µm；'
            f'电压 V，余量 mV</caption><thead><tr><th scope="col">器件</th><th scope="col">类型</th><th scope="col">区域</th><th scope="col">W/L</th>'
            '<th scope="col">Vgs</th><th scope="col">Vds</th><th scope="col">Vov</th><th scope="col">Id</th><th scope="col">gm</th><th scope="col">gds</th>'
            '<th scope="col">ro</th><th scope="col">Cgs</th><th scope="col">Cgd</th><th scope="col">饱和余量</th></tr></thead><tbody>'
            + "".join(rows) + f'</tbody></table></div><p class="{U["note"]}">{cap}</p>')

    # ---- 可调参数（可修改）
    if variables:
        before = {}
        if kind == "optimize":
            scan_nom = prim["scan"][-1]["values"] if prim.get("scan") else {}
            before = {v["name"]: scan_nom.get(v["name"]) for v in variables}
        rows = []
        for v in variables:
            n = v["name"]
            unit = v.get("unit") or ""
            cur_s = _with_unit(v["value"], unit)
            lo, hi = v.get("lo"), v.get("hi")
            rng = f"[{E(lo, _u(unit))}, {E(hi, _u(unit))}]" if lo is not None and hi is not None else "（未给范围）"
            attrs = (f' data-lo="{lo}" data-hi="{hi}" data-range="{esc(rng)}"' if lo is not None and hi is not None and lo < hi else "")
            btxt = E(before.get(n), _u(unit)) if before and before.get(n) is not None else ""
            rows.append(f'<tr><td><label for="{root}-v-{esc(n)}">{esc(v.get("label") or n)}</label></td>'
                        f'<td>{btxt}</td><td><input class="{U["field"]}" id="{root}-v-{esc(n)}" data-name="{esc(n)}" value="{esc(cur_s)}"'
                        f'{attrs} aria-describedby="{root}-e-{esc(n)}"></td><td>{rng}{"，对数坐标" if v.get("log") else ""}</td>'
                        f'<td><label class="c-chk"><input type="checkbox" data-lock="{esc(n)}"{" checked" if v.get("locked") else ""}>锁定</label></td>'
                        f'<td class="err" id="{root}-e-{esc(n)}" data-err="{esc(n)}" role="alert"></td></tr>')
        body = (f'<form data-form novalidate><div class="tw"><table class="{U["tbl"]}"><caption class="{U["note"]}">改好数值后提交：'
                f'助手会按这组数值重新分析（勾了“锁定”的量调参时不会动）。</caption><thead><tr><th scope="col">参数</th>'
                + ("<th scope=\"col\">调参前</th>" if before else "") + '<th scope="col">新数值（可带单位后缀）</th><th scope="col">允许范围</th>'
                '<th scope="col">锁定</th><th scope="col"><span class="sr-only">校验</span></th></tr></thead><tbody>' + "".join(rows) +
                '</tbody></table></div><div class="actions"><button type="submit" class="' + U["btn"] + '">按这些数值重新分析</button>'
                f'<p class="c-status" role="status" data-status></p></div><textarea data-req rows="4" readonly hidden aria-label="重新分析的请求"></textarea></form>')
        sec("vars", "可调参数", body)

    # ---- 零极点
    poles, zeros = (base or {}).get("poles") or [], (base or {}).get("zeros") or []
    items = "".join(f'<li>p{i + 1}：{E(abs(p["real"]) / TWO_PI, "Hz")}' + (f" ± {E(abs(p['imag']) / TWO_PI, 'Hz')}" if abs(p["imag"]) > 1e-9 * max(abs(p["real"]), 1) else "")
                    + ("（右半平面）" if p["real"] > 0 else "") + "</li>" for i, p in enumerate(poles[:6]))
    items += "".join(f'<li>z{i + 1}：{E(abs(z["real"]) / TWO_PI, "Hz")}' + ("（右半平面）" if z["real"] > 0 else "（左半平面）") + "</li>"
                     for i, z in enumerate(zeros[:4]))
    grid = ""
    if poles or zeros:
        grid += _fig(_tri(lambda w: pz_chart(w, poles, zeros)), "× 极点　○ 零点")
    if cur.get("step"):
        t, y = cur["step"]["t"], cur["step"]["y"]
        grid += _fig(_tri(lambda w: chart(w, [("闭环阶跃", 1, [x * 1e9 for x in t], y)], xlabel="时间 (ns)", ylabel="v(out) / 阶跃幅度 (V/V)",
                                          label="闭环阶跃响应", refs=({"y": 1.0, "label": "终值 1"},))),
                     "闭环阶跃响应（单位阶跃归一化）：" + "，".join(x for x in [
                         "上升 " + F(cl.get("rise_ns"), 2) + " ns" if cl.get("rise_ns") is not None else "",
                         "过冲 " + F(cl.get("overshoot_pct"), 1) + " %" if cl.get("overshoot_pct") is not None else "",
                         "建立（2%）" + F(cl.get("settle_ns"), 2) + " ns" if cl.get("settle_ns") is not None else ""] if x))
    if grid:
        sec("pz", "零极点与阶跃", f'<div class="c-grid">{grid}</div><ul class="c-list">{items}</ul>')

    # ---- 频率响应与噪声
    bod = cur.get("bode") or {}
    if bod:
        f = bod["f"]
        ser = [("开环 |A|", 1, f, bod["mag_db"])] + ([("闭环 |H|", 2, cur["cl"]["f"], cur["cl"]["mag_db"])] if cur.get("cl") else [])
        body = _fig(_tri(lambda w: chart(w, ser, xlog=True, xlabel="频率 (Hz)", ylabel="幅度 (dB)", label="开环与闭环幅频特性",
                                         refs=({"y": 0.0, "label": "0 dB"},))), "幅频特性：开环增益与闭环响应")
        body += _fig(_tri(lambda w: chart(w, [("∠A", 1, f, bod["phase"])], xlog=True, xlabel="频率 (Hz)", ylabel="相位 (°)", label="开环相位",
                                          refs=({"y": -180.0, "label": "−180°"},))), "开环相位")
        lp = cur.get("loop") or {}
        if lp:
            refs = [{"y": 0.0, "label": "穿越 " + E(loop.get("f_ug_hz"), "Hz")}]
            body += _fig(_tri(lambda w: chart(w, [("|T|", 1, lp["f"], lp["mag_db"])], xlog=True, xlabel="频率 (Hz)", ylabel="环路增益 (dB)",
                                             label="环路增益", refs=refs)),
                         f"环路增益 T = β·A（β = {(base or {}).get('setup', {}).get('beta', 1.0):g}）：相位裕度 {F(loop.get('pm_deg'), 1)}°，"
                         f"增益裕度 {F(loop.get('gm_db'), 1)} dB，穿越频率 {E(loop.get('f_ug_hz'), 'Hz')}")
        sec("freq", "频率响应", body)
    nz = cur.get("noise") or {}
    if nz:
        ser = [("输入等效噪声", 1, nz["f"], nz["en_nv"])]
        if cur.get("cl_noise"):
            ser.append(("闭环输出噪声", 2, cur["cl_noise"]["f"], cur["cl_noise"]["so_nv2"]))
        sec("noise", "噪声", _fig(_tri(lambda w: chart(w, ser, xlog=True, ylog=True, xlabel="频率 (Hz)", ylabel="噪声 (nV/√Hz)", label="噪声谱",
                                                   refs=({"y": m.get("en_floor_nv"), "label": "热噪声底"},) if m.get("en_floor_nv") else ())),
             f"输入等效噪声 @1 kHz {F(m.get('en_1k_nv'), 1)} nV/√Hz，闪烁拐点 {E(m.get('flicker_hz'), 'Hz')}，输出 RMS "
             f"{E((m.get('noise_rms_uv') or 0) * 1e-6, 'V')}（{'闭环' if m.get('noise_closed') else '开环'}）"))

    # ---- 各类结果自己的部分
    if kind == "optimize":
        sec("opt", "迭代调参", _optimize(prim, variables, U))
    elif kind == "sweep":
        sec("sweep", "扫描", _sweep(prim, variables))
    elif kind == "sweep2":
        sec("sweep2", "二维扫描", _sweep2(prim, variables))
    elif kind == "sensitivity":
        sec("sens", "偏置 ↔ 小信号", _sensitivity(prim, U))
    elif kind == "spectre":
        sec("spec", "Spectre 复核", _spectre(prim, U))

    warns = (base or {}).get("warnings") or []
    if warns:
        add('<section><h2>需要留意</h2><ul class="c-list warn">' + "".join(f"<li>{esc(x)}</li>" for x in warns) + "</ul></section>")
    body = "".join(H)
    return _shell(body, fragment, root, path)


def _u(unit: str) -> str:
    return {"m": "m", "ohm": "Ω"}.get(unit, unit)


def _with_unit(v, unit: str) -> str:
    """输入框里的写法：电压类写普通小数，其余带 SPICE 后缀（1.08p、20.1u）。"""
    if v is None:
        return ""
    if (unit or "").lower() in ("v", "", "db", "deg", "pct"):
        return "%.4g" % v
    a = abs(v)
    for sc, sfx in ((1e9, "g"), (1e6, "meg"), (1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p"), (1e-15, "f")):
        if a >= sc * 0.9995 or sc == 1e-15:
            return "%.4g%s" % (v / sc, sfx)
    return "%.4g" % v


def _optimize(prim, variables, U) -> str:
    tr = prim.get("trace") or []
    out = []
    if tr:
        its = [t["it"] for t in tr]
        fs = [max(t["F"], 1e-12) for t in tr]
        cells = [_fig(chart(360, [("F", 1, its, fs)], ylog=True, xlabel="迭代步", ylabel="目标函数 F", label="目标函数随迭代步的变化"),
                      "目标函数 F（对数坐标；0 表示硬约束全部满足）")]
        for k in tr[0].get("metrics", {}):
            vals = [(t["metrics"].get(k) if t["metrics"].get(k) is not None else float("nan")) for t in tr]
            cells.append(_fig(chart(360, [(k, 1, its, vals)], xlabel="迭代步", ylabel=k, label=f"{k} 随迭代步的变化"), f"{k} 随迭代步的变化"))
        out.append('<div class="c-grid small">' + "".join(cells) + "</div>")
    rows = []
    scan_nom = prim["scan"][-1]["values"] if prim.get("scan") else {}
    for v in variables:
        n = v["name"]
        if n not in prim.get("values", {}):
            continue
        lo, hi = v.get("lo"), v.get("hi")
        unit = _u(v.get("unit") or "")
        bar = range_bar(lo, hi, v.get("log"), scan_nom.get(n), prim["values"][n]) if lo is not None and hi is not None and hi > lo else ""
        rows.append(f'<tr><td>{esc(v.get("label") or n)}{"（锁定）" if v.get("locked") else ""}</td><td>{E(scan_nom.get(n), unit)}</td>'
                    f'<td class="strong">{E(prim["values"][n], unit)}</td><td>[{E(lo, unit)}, {E(hi, unit)}]</td><td>{bar}</td></tr>')
    tbl = (f'<div class="tw"><table class="{U["tbl"]}"><caption class="{U["note"]}">空心圆是调参前的位置，实心圆是调参后的位置；'
           f'落在范围两端的量，放宽范围可能继续改善。</caption><thead><tr><th scope="col">参数</th><th scope="col">调参前</th><th scope="col">调参后</th>'
           '<th scope="col">范围</th><th scope="col">在范围里的位置</th></tr></thead><tbody>' + "".join(rows) + "</tbody></table></div>")
    st = prim.get("scan_stats") or {}
    lines = []
    if prim.get("achieved"):
        lines.append(f"全部目标达成，硬约束残差 {prim.get('residual', 0):.3g}，用时 {E(prim.get('elapsed'), 's')}。")
    else:
        lines.append("有目标没达成：" + "；".join(prim.get("unmet") or []))
    if st:
        lines.append(f"粗扫描 {st.get('n')} 点，可行 {st.get('feasible')} 点" + (f"（偏置自愈救回 {st['repaired']} 点）" if st.get("repaired") else "")
                     + ("；不可行原因：" + "，".join(f"{k} {v} 点" for k, v in st["reasons"].items()) if st.get("reasons") else ""))
        lines += st.get("hints") or []
    lines += prim.get("messages") or []
    if prim.get("active_bounds"):
        lines.append("顶在边界上：" + "；".join(prim["active_bounds"]))
    strips = ""
    scan = prim.get("scan") or []
    if scan and scan[0].get("u"):
        names = list(scan[0]["values"].keys())
        feas = [p.get("feasible") for p in scan]
        strips = '<div class="c-grid small">' + "".join(
            f'<figure>{_strip([p["u"][j] for p in scan], feas, len(scan) - 1)}<figcaption>{esc(n)}：可行点在上行，不可行点在下行，圆圈是起点</figcaption></figure>'
            for j, n in enumerate(names)) + "</div>"
    out.append(f'<h3>调参前后</h3>{tbl}<h3>粗扫描分布</h3>{strips}<ul class="c-list">' + "".join(f"<li>{esc(x)}</li>" for x in lines) + "</ul>")
    return "".join(out)


def _sweep(prim, variables) -> str:
    xs = prim.get("values") or []
    pts = prim.get("points") or []
    if not pts:
        return '<p class="c-note">没有扫描点。</p>'
    vinfo = next((v for v in variables if v["name"] == prim.get("variable")), None)
    log = bool(vinfo.get("log")) if vinfo else all(x > 0 for x in xs)
    unit = _u((vinfo or {}).get("unit") or "")
    xlabel = f"{prim.get('variable')} ({unit})".replace(" ()", "")
    metrics = [k for k in SWEEP_METRICS if any(k in (p.get("metrics") or {}) for p in pts)]
    metrics += [k for k in (pts[0].get("metrics") or {}) if k not in metrics and any((p.get("metrics") or {}).get(k) is not None for p in pts)][:4]
    cells = []
    for k in metrics[:10]:
        good = [(p["value"], (p.get("metrics") or {}).get(k)) for p in pts if p.get("ok") and (p.get("metrics") or {}).get(k) is not None]
        bad = [(p["value"], (p.get("metrics") or {}).get(k)) for p in pts if not p.get("ok")]
        ser = [(k, 1, [a for a, _ in good], [b for _, b in good])]
        if bad:
            ser.append(("不收敛 / 不可行", 4, [a for a, _ in bad], [b for _, b in bad if b is not None]))
        cells.append(_fig(chart(360, ser, xlog=log, xlabel=xlabel, ylabel=k, label=f"{k} 随 {prim.get('variable')} 的变化"), f"{k} 随 {prim.get('variable')} 的变化"))
    nok = sum(1 for p in pts if p.get("ok"))
    return (f'<p class="c-note">扫 {esc(prim.get("variable"))}，{len(xs)} 点，{nok} 点收敛；其余参数保持当前值。</p>'
            '<div class="c-grid small">' + "".join(cells) + "</div>")


def _sweep2(prim, variables) -> str:
    ok = prim.get("ok") or []
    z = prim.get("z") or []
    return _fig(heat(600, prim.get("x") or [], prim.get("y") or [], z, ok, prim.get("xlabel") or "", prim.get("ylabel") or ""),
                f"{prim.get('metric')} 的等值分布：颜色越深数值越大；打叉的格子不收敛或没有这个指标。")


def _bar(s, scale):
    if s is None or not math.isfinite(s):
        return ""
    w_ = min(abs(s) / scale, 1.0) * 50.0
    left = 50.0 if s >= 0 else 50.0 - w_
    return f'<span class="bar{" neg" if s < 0 else ""}" aria-hidden="true"><i style="left:{left:.1f}%;width:{w_:.1f}%"></i></span>'


def _sensitivity(prim, U) -> str:
    ms = prim.get("metric_sensitivity") or {}
    names, metrics, S = ms.get("names") or [], ms.get("metrics") or [], ms.get("S") or []
    out = []
    if names and metrics:
        blocks = []
        for j, mk in enumerate(metrics):
            okv = ms.get("ok") or [True] * len(names)
            pairs = sorted([(S[i][j], names[i]) for i in range(len(names)) if okv[i] and S[i][j] is not None], key=lambda t: -abs(t[0]))[:5]
            if not pairs:
                continue
            scale = max(abs(s) for s, _ in pairs) or 1.0
            rows = "".join(f'<tr><td>{esc(n)}</td><td class="strong">{s:+.2f}</td><td>{_bar(s, scale)}</td></tr>' for s, n in pairs)
            blocks.append(f'<div class="tw"><table class="{U["tbl"]}"><caption>{esc(mk)}（当前 {MT._fmt(mk, (ms.get("base") or [None] * len(metrics))[j])}）</caption>'
                          '<thead><tr><th scope="col">参数（动 2%）</th><th scope="col">灵敏度</th><th scope="col">影响</th></tr></thead>'
                          f"<tbody>{rows}</tbody></table></div>")
        out.append('<h3>各指标对设计变量的灵敏度</h3><p class="' + U["note"] + '">灵敏度 = (指标的变化比例) ÷ (参数的变化比例)；正数表示同向变化。每张表只列影响最大的 5 个参数。</p>'
                   '<div class="c-grid small">' + "".join(blocks) + "</div>")
    el = prim.get("elasticity") or {}
    if el.get("devices"):
        rows = "".join(f'<tr><td>{esc(d["name"])}</td><td>{d.get("gm", 0):+.2f}</td><td>{d.get("gds", 0):+.2f}</td><td>{d.get("gmb", 0):+.2f}</td></tr>'
                       for d in el["devices"])
        out.append('<h3>直流增益对每只管子小信号参数的弹性</h3><div class="tw"><table class="' + U["tbl"] + '"><caption>∂ln|A| / ∂ln(参数)：</caption>'
                   '<thead><tr><th scope="col">器件</th><th scope="col">gm</th><th scope="col">gds</th><th scope="col">gmb</th></tr></thead>'
                   f"<tbody>{rows}</tbody></table></div>")
    dev = prim.get("device") or []
    if dev:
        def f4(x):
            return "—" if x is None or not math.isfinite(x) else f"{x:+.2f}"
        rows = "".join(f'<tr><td>{esc(d["name"])}</td><td>{F(d.get("vov"))}</td><td>{E(d.get("gm"), "S")}</td><td>{E(d.get("gds"), "S")}</td>'
                       f'<td>{f4(d.get("dln_gm_dvgs"))}</td><td>{f4(d.get("dln_gm_dvds"))}</td><td>{f4(d.get("dln_gds_dvds"))}</td></tr>' for d in dev)
        out.append('<h3>每只管子：gm、gds 对偏置的灵敏度</h3><div class="tw"><table class="' + U["tbl"] + '"><caption>单位 1/V；平方律下 ∂ln gm/∂Vgs = 1/Vov，</caption>'
                   '<thead><tr><th scope="col">器件</th><th scope="col">Vov</th><th scope="col">gm</th><th scope="col">gds</th><th scope="col">∂ln gm/∂Vgs</th>'
                   '<th scope="col">∂ln gm/∂Vds</th><th scope="col">∂ln gds/∂Vds</th></tr></thead>'
                   f"<tbody>{rows}</tbody></table></div>")
    wins = prim.get("bias_windows") or {}
    if wins:
        rows = "".join(f'<tr><td>{esc(k)}</td><td>{E(w_.get("nominal"), "V")}</td><td>{E(w_.get("lo"), "V")} – {E(w_.get("hi"), "V")}</td>'
                       f'<td>{esc(w_.get("lo_why") or "")} / {esc(w_.get("hi_why") or "")}</td></tr>' for k, w_ in wins.items())
        out.append('<h3>偏置电压的可调窗口</h3><div class="tw"><table class="' + U["tbl"] + '"><caption>窗口两端各受哪只管子退出饱和限制</caption>'
                   '<thead><tr><th scope="col">偏置源</th><th scope="col">当前</th><th scope="col">所有管子仍饱和的范围</th><th scope="col">下限原因 / 上限原因</th></tr></thead>'
                   f"<tbody>{rows}</tbody></table></div>")
    return "".join(out)


def _spectre(prim, U) -> str:
    rows = prim.get("rows") or []
    if not rows:
        return '<p class="c-note">这次复核没有可比的项。</p>'
    groups, last = [], None
    for r in rows:
        if r["group"] != last:
            groups.append([r["group"], []])
            last = r["group"]
        groups[-1][1].append(r)
    body = []
    for g, rs in groups:
        trs = "".join(f'<tr><td>{esc(r["item"])}</td><td>{_cv(r["engine"])}</td><td>{_cv(r["spectre"])}</td><td>{esc(r.get("unit") or "")}</td>'
                      f'<td>{"%.2f%%" % (r["err"] * 100) if r.get("err") is not None else "—"}</td></tr>' for r in rs)
        worst = max((r["err"] or 0.0) for r in rs) if rs else 0.0
        body.append(f'<div class="tw"><table class="{U["tbl"]}"><caption>{esc(g)}：本组最大相对误差 {worst * 100:.2f}%</caption><thead><tr>'
                    '<th scope="col">项目</th><th scope="col">引擎</th><th scope="col">Spectre</th><th scope="col">单位</th><th scope="col">相对误差</th></tr></thead>'
                    f"<tbody>{trs}</tbody></table></div>")
    mt = prim.get("meta") or {}
    return (f'<p class="{U["note"]}">Spectre 那边用的是 {esc(mt.get("models") or "")} 模型，工作点与引擎一致（节点电压用引擎解做初值）。'
            f'直流、器件参数相差小，说明工作点和模型对得上；交流有差异多半来自一级模型与 BSIM4 的模型差别。</p>'
            '<div class="c-grid">' + "".join(body) + "</div>")


def _cv(v):
    if v is None or (isinstance(v, float) and not math.isfinite(v)):
        return "—"
    if isinstance(v, (int, float)):
        return eng(v) if (abs(v) >= 1e4 or abs(v) < 1e-3) and v != 0 else "%.4g" % v
    return esc(v)


# ---------------------------------------------------------------- 外壳
def _shell(body: str, fragment: bool, root: str, path: str) -> str:
    tokens = (
        "--cml-fg:#171717;--cml-muted:#5c5c5c;--cml-border:rgba(0,0,0,.14);--cml-grid:rgba(0,0,0,.06);"
        "--cml-s1:#0070f3;--cml-s2:#171717;--cml-s3:#7928ca;--cml-s4:#de1d8d;--cml-s5:#666666;--cml-s6:#0a72ef;--cml-warn:#a8200d;"
        "--cml-surface:#ffffff;--cml-accent:#171717;--cml-focus:hsla(212,100%,48%,1);"
        "--font-sans:'Segoe UI Variable Text','Segoe UI','PingFang SC','Microsoft YaHei UI',sans-serif;"
        "--font-mono:'Cascadia Mono','Consolas','JetBrains Mono',ui-monospace,monospace;"
        "--fs-1:2rem;--fs-2:1.5rem;--fs-3:1.25rem;--fs-4:1rem;--fs-5:.875rem;--fs-6:.75rem;"
        "--sp-1:4px;--sp-2:8px;--sp-3:16px;--sp-4:32px;--r-sm:6px;--r-md:8px;--r-lg:12px;--t-fast:150ms")
    frag_tokens = (
        "--cml-fg:var(--foreground);--cml-muted:var(--muted-foreground);--cml-border:var(--border);"
        "--cml-grid:color-mix(in srgb,var(--border) 55%,transparent);--cml-s1:var(--viz-series-1);--cml-s2:var(--viz-series-2);"
        "--cml-s3:var(--viz-series-3);--cml-s4:var(--viz-series-4);--cml-s5:var(--viz-series-5);--cml-s6:var(--viz-series-6);"
        "--cml-warn:var(--red);--cml-surface:var(--card);--cml-accent:var(--primary);--cml-focus:var(--ring);")
    b1, b1i, b2, b2i = ("560px", "561px", "1000px", "1001px") if fragment else ("624px", "625px", "1064px", "1065px")
    css = """
@ROOT@{@TOKENS@;font-family:var(--font-sans);color:var(--cml-fg);line-height:1.5;font-size:var(--fs-4)}
@ROOT@ *{box-sizing:border-box}
@ROOT@ h1{font-size:var(--fs-1);font-weight:600;letter-spacing:-.02em;line-height:1.2;margin:0}
@ROOT@ h2{font-size:var(--fs-3);font-weight:600;letter-spacing:-.01em;line-height:1.25;margin:0 0 var(--sp-2)}
@ROOT@ h3{font-size:var(--fs-4);font-weight:600;margin:var(--sp-3) 0 var(--sp-2)}
@ROOT@ section{margin-top:var(--sp-4)}
@ROOT@ .eyebrow{font-family:var(--font-mono);font-size:var(--fs-6);letter-spacing:.08em;text-transform:uppercase;color:var(--cml-muted);margin:0}
@ROOT@ .c-meta{color:var(--cml-muted);font-size:var(--fs-5);margin:var(--sp-1) 0 0}
@ROOT@ .c-head{margin-top:0}
@ROOT@ .kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:var(--sp-2);margin-top:var(--sp-3)}
@ROOT@ .kpi{background:var(--cml-surface);box-shadow:0 0 0 1px var(--cml-border);border-radius:var(--r-md);padding:var(--sp-3)}
@ROOT@ .kpi .l{font-size:var(--fs-6);color:var(--cml-muted);letter-spacing:.02em;margin:0}
@ROOT@ .kpi .v{font-size:var(--fs-2);font-weight:600;letter-spacing:-.02em;font-variant-numeric:tabular-nums;line-height:1.2;margin:var(--sp-1) 0}
@ROOT@ .kpi .s{font-size:var(--fs-6);color:var(--cml-muted);margin:0}
@ROOT@ .c-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:var(--sp-3)}
@ROOT@ .c-grid.small{grid-template-columns:repeat(auto-fit,minmax(300px,1fr))}
@ROOT@ figure{margin:0;min-width:0}
@ROOT@ figcaption{font-size:var(--fs-6);color:var(--cml-muted);margin-top:var(--sp-1)}
@ROOT@ svg.chart{display:block;width:100%;height:auto;margin:0 auto}
@ROOT@ .vsm,.vmd,.vxl{display:none}
@ROOT@ .vsm svg{max-width:440px}@ROOT@ .vmd svg{max-width:760px}@ROOT@ .vxl svg{max-width:1250px}
@ROOT@ .vsm svg,.vmd svg,.vxl svg{margin:0 auto}
@media (max-width:@B1@){@ROOT@ .vsm{display:block}}
@media (min-width:@B1I@) and (max-width:@B2@){@ROOT@ .vmd{display:block}}
@media (min-width:@B2I@){@ROOT@ .vxl{display:block}}
@ROOT@ .sch-tall{display:block}@ROOT@ .sch-wide{display:none}
@ROOT@ .sch-tall svg{max-width:520px;margin:0}
@media (min-width:@B2I@){@ROOT@ .sch-wide{display:block}@ROOT@ .sch-tall{display:none}}
@ROOT@ svg text{fill:var(--cml-fg);font-size:12px;font-family:var(--font-sans)}
@ROOT@ .sch-wide svg text{font-size:13.5px}
@ROOT@ .sch-tall svg text{font-size:12.5px}
@ROOT@ svg.chart .lab{fill:var(--cml-muted)}
@ROOT@ svg.chart .grid{stroke:var(--cml-grid);stroke-width:1}
@ROOT@ svg.chart .frame{fill:none;stroke:var(--cml-border)}
@ROOT@ svg.chart .ref{stroke:var(--cml-muted);stroke-width:1;stroke-dasharray:4 3}
@ROOT@ svg.chart path{fill:none;stroke-width:1.8;stroke-linejoin:round}
@ROOT@ svg.chart path.sym{stroke:var(--cml-fg);stroke-width:1.6}
@ROOT@ svg.chart circle.sym{fill:none;stroke:var(--cml-fg);stroke-width:1.6}
@ROOT@ svg.chart path.s1{stroke:var(--cml-s1)}@ROOT@ svg.chart path.s2{stroke:var(--cml-s2)}@ROOT@ svg.chart path.s3{stroke:var(--cml-s3)}
@ROOT@ svg.chart path.s4{stroke:var(--cml-s4)}@ROOT@ svg.chart path.s5{stroke:var(--cml-s5)}@ROOT@ svg.chart path.s6{stroke:var(--cml-s6)}
@ROOT@ svg.chart path.s1,.s2,.s3,.s4,.s5,.s6 — no-op
@ROOT@ svg.chart circle.m1{fill:var(--cml-s1)}@ROOT@ svg.chart circle.m4{fill:var(--cml-s4)}
@ROOT@ svg.chart circle.ring{fill:none;stroke:var(--cml-fg);stroke-width:1.4}
@ROOT@ svg.chart rect.fail{fill:var(--cml-grid);stroke:var(--cml-muted);stroke-width:1;stroke-dasharray:3 3}
@ROOT@ svg.chart text.onfill{fill:#ffffff}
@ROOT@ .sch line,.sch polyline{stroke:var(--cml-fg);stroke-width:1.4;fill:none}
@ROOT@ .sch line.rail{stroke-width:2.2}
@ROOT@ .sch .sym,.sch circle,.sch rect{fill:none;stroke:var(--cml-fg);stroke-width:1.4}
@ROOT@ .sch circle.dot{fill:var(--cml-fg);stroke:none}
@ROOT@ .sch .sym-t{font-weight:500}
@ROOT@ .sch .net-t{fill:var(--cml-muted)}
@ROOT@ .sch .out-t{font-weight:600}
@ROOT@ .c-list{margin:var(--sp-2) 0 0;padding-left:1.25em}
@ROOT@ .c-list li{margin:2px 0}
@ROOT@ .warn{color:var(--cml-warn)}
@ROOT@ .c-note{color:var(--cml-muted);font-size:var(--fs-5);margin:var(--sp-1) 0}
@ROOT@ table{width:100%;border-collapse:collapse;font-size:var(--fs-5)}
@ROOT@ caption{text-align:left;color:var(--cml-muted);font-size:var(--fs-6);padding:0 0 var(--sp-1)}
@ROOT@ th,@ROOT@ td{padding:6px 8px;border-bottom:1px solid var(--cml-grid);white-space:nowrap;text-align:right;font-variant-numeric:tabular-nums}
@ROOT@ th:first-child,@ROOT@ td:first-child{text-align:left}
@ROOT@ th{color:var(--cml-muted);font-weight:500}
@ROOT@ td.strong{font-weight:600}
@ROOT@ tr.bad td{color:var(--cml-warn)}
@ROOT@ .tw{overflow-x:auto}
@ROOT@ .bar{display:inline-block;position:relative;width:110px;height:10px;background:var(--cml-grid);border-radius:5px;vertical-align:middle}
@ROOT@ .bar i{position:absolute;top:0;bottom:0;background:var(--cml-s1);border-radius:5px}
@ROOT@ .bar.neg i{background:var(--cml-s4)}
@ROOT@ .c-chk{white-space:nowrap}
@ROOT@ .sr-only{position:absolute;width:1px;height:1px;margin:-1px;padding:0;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
@ROOT@ .actions{display:flex;flex-wrap:wrap;align-items:center;gap:var(--sp-2);margin-top:var(--sp-2)}
@ROOT@ .c-status{margin:0;font-size:var(--fs-5);color:var(--cml-muted)}
@ROOT@ textarea{width:100%;margin-top:var(--sp-2);font:inherit;font-family:var(--font-mono);font-size:var(--fs-5);padding:var(--sp-2);color:var(--cml-fg)}
@ROOT@ [aria-invalid=true]{outline:2px solid var(--cml-warn);outline-offset:1px}
@ROOT@ .err{color:var(--cml-warn);font-size:var(--fs-6);text-align:left;white-space:normal;min-width:9em}
"""
    page_css = """
@ROOT@{max-width:1256px;margin:0 auto;padding:var(--sp-4) var(--sp-3)}
@ROOT@ .kpi{background:var(--cml-surface)}
@ROOT@ .c-tbl th,@ROOT@ .c-tbl td{padding:6px 10px}
@ROOT@ .btn-primary{font:inherit;font-weight:500;padding:8px 16px;border:0;border-radius:var(--r-sm);background:var(--cml-accent);color:#ffffff}
@ROOT@ input:not([type=checkbox]){font:inherit;font-family:var(--font-mono);font-size:var(--fs-5);padding:5px 8px;border:1px solid var(--cml-border);border-radius:var(--r-sm);background:var(--cml-surface);color:var(--cml-fg);width:9em;text-align:right}
@ROOT@ textarea{border:1px solid var(--cml-border);border-radius:var(--r-sm);background:var(--cml-surface)}
@ROOT@ :is(button,input,textarea):focus-visible{outline:2px solid var(--cml-focus);outline-offset:2px}
@ROOT@ .btn-primary:hover{opacity:.85;transition:opacity var(--t-fast)}
"""
    css = css.replace("@ROOT@", "#" + root).replace("@TOKENS@", frag_tokens if fragment else tokens)
    css = css.replace("@B1@", b1).replace("@B1I@", b1i).replace("@B2@", b2).replace("@B2I@", b2i)
    css = "\n".join(ln for ln in css.splitlines() if "no-op" not in ln)
    if not fragment:
        css += page_css.replace("@ROOT@", "#" + root)
    script = _JS.replace("@ROOT@", root).replace("@PATH@", json.dumps(path)).replace("@SEND@", _SEND_FRAG if fragment else _SEND_PAGE)
    if fragment:
        return f'<div id="{root}" class="cml">\n<style>{css}</style>\n{body}\n<script>{script}</script>\n</div>'
    return ("<!doctype html>\n<html lang=\"zh-CN\" data-zcode-design>\n<head>\n<meta charset=\"utf-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
            f"<title>{esc(os.path.splitext(os.path.basename(path or 'panel'))[0])} · CMOS Studio</title>\n<style>{css}</style>\n</head>\n"
            f'<body style="margin:0;background:#fafafa">\n<div id="{root}" class="cml">{body}</div>\n<script>{script}</script>\n</body>\n</html>\n')


_JS = r"""
(function () {
  var root = document.getElementById("@ROOT@");
  if (!root) return;
  var form = root.querySelector("[data-form]"), st = root.querySelector("[data-status]"), out = root.querySelector("[data-req]");
  if (!form) return;
  var SC = { f: 1e-15, p: 1e-12, n: 1e-9, u: 1e-6, "µ": 1e-6, m: 1e-3, k: 1e3, meg: 1e6, g: 1e9, t: 1e12 };
  function parse(s) {
    var m = /^\s*([-+]?(?:\d+\.?\d*|\.\d+))([a-zA-Zµ]*)\s*$/.exec(s || "");
    if (!m) return NaN;
    var k = (m[2] || "").toLowerCase();
    if (k === "") return parseFloat(m[1]);
    return SC[k] === undefined ? NaN : parseFloat(m[1]) * SC[k];
  }
  function restore(w) {
    var v = w && w.modelContent && w.modelContent.values;
    if (!v) return;
    Object.keys(v).forEach(function (n) {
      var inp = root.querySelector('input[data-name="' + n + '"]');
      if (inp) inp.value = v[n];
    });
  }
  restore(window.zcode && window.zcode.widgetState);
  window.addEventListener("zcode:set_globals", function (ev) {
    var g = ev && ev.detail && ev.detail.globals;
    if (g) restore(g.widgetState);
  });
  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var vals = {}, locks = [], bad = 0, first = null;
    Array.prototype.forEach.call(form.querySelectorAll("input[data-name]"), function (inp) {
      var v = parse(inp.value), lo = inp.dataset.lo, hi = inp.dataset.hi, msg = "";
      var err = root.querySelector('[data-err="' + inp.dataset.name + '"]');
      if (isNaN(v)) msg = "认不出这个数";
      else if (lo && (v < parseFloat(lo) || v > parseFloat(hi))) msg = "超出范围 " + inp.dataset.range;
      inp.setAttribute("aria-invalid", msg ? "true" : "false");
      if (err) err.textContent = msg;
      if (msg) { bad++; if (!first) first = inp; return; }
      vals[inp.dataset.name] = inp.value.trim();
      var ck = root.querySelector('input[data-lock="' + inp.dataset.name + '"]');
      if (ck && ck.checked) locks.push(inp.dataset.name);
    });
    if (bad) { st.textContent = "有 " + bad + " 个值不合法，已保留你填的内容；改好再提交。"; if (first) first.focus(); return; }
    var req = "用 cmos-studio 重新分析 " + @PATH@ + "：values=" + JSON.stringify(vals) +
      (locks.length ? "，锁定（不要动）：" + locks.join(", ") : "") +
      "。先按这组数值给出基线（增益、GBW、相位裕度、功耗、摆幅、各管工作点），再判断是否需要调参；需要时保持锁定的量不变，完成后更新面板。";
    out.value = req;
    out.hidden = false;
    @SEND@
  });
})();
"""

_SEND_FRAG = r"""
    if (window.zcode && window.zcode.sendFollowUpMessage) {
      st.textContent = "正在发给助手…";
      window.zcode.sendFollowUpMessage({ prompt: req, title: "按新数值重新分析" }).then(function () {
        st.textContent = "已发给助手：它会按这组数值重新分析并更新面板。";
        if (window.zcode.setWidgetState) {
          window.zcode.setWidgetState({ modelContent: { values: vals, locked: locks }, privateContent: null }).catch(function () {});
        }
      }).catch(function () { st.textContent = "没有发出去：可以复制下面的文字，自己发给助手。"; out.focus(); out.select(); });
    } else { st.textContent = "复制下面的文字发给助手："; out.focus(); out.select(); }
"""

_SEND_PAGE = r"""
    st.textContent = "请求已生成在下面：复制后粘贴给 cmos-studio 助手即可。";
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(req).then(function () { st.textContent = "请求已复制：粘贴给 cmos-studio 助手即可。"; },
          function () { out.focus(); out.select(); });
        return;
      }
    } catch (e) {}
    out.focus();
    out.select();
"""


# ---------------------------------------------------------------- 入口
def build(out_dir: str | None = None, source: str = "latest", title: str = "") -> dict:
    """生成面板：聊天内嵌片段（cmos-panel.html）和独立页面（cmos-panel-page.html）。"""
    try:
        doc = load(source)
        d = out_dir or os.path.join(api.out_dir(), "panel")
        os.makedirs(d, exist_ok=True)
        root = "cmlos-" + time.strftime("%H%M%S")
        frag_path = os.path.join(d, "cmos-panel.html")
        page_path = os.path.join(d, "cmos-panel-page.html")
        with open(frag_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(render(doc, title=title, fragment=True, root=root))
        with open(page_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(render(doc, title=title, fragment=False, root=root))
        size = os.path.getsize(frag_path) / 1e6
        kind = doc["kind"]
        mt = doc.get("meta") or {}
        text = (f"面板已生成（来源：{KIND_CN.get(kind, kind)}，{mt.get('title') or ''}，{mt.get('time') or ''}）。\n"
                f"- 内嵌片段：{frag_path}（{size:.2f} MB）\n"
                f"- 独立页面：{page_path}\n"
                f'在回复里单独一行写 ::visualize{{"path":"{frag_path.replace(chr(92), "/")}"}} 就能直接显示；'
                f"独立页面可以用浏览器打开。面板里可以改参数数值，提交后会生成一条重新分析的请求。\n"
                + ("片段超过 1 MB，宿主可能不显示：请改用独立页面的链接。\n" if size > 1.0 else ""))
        return api._ok(text, {"fragment": frag_path, "page": page_path, "source": kind, "bytes": int(size * 1e6)},
                       {"fragment": frag_path, "page": page_path})
    except Exception as ex:                                      # noqa: BLE001
        return api.fail(f"{type(ex).__name__}: {ex}")
