"""PDK 参数提取：在虚拟机里用 Spectre 跑一批单管试验，把 BSIM4（n18 / p18）拟合成引擎的一级模型卡。

一级模型不可能在全偏置范围贴合 BSIM4（速度饱和、DIBL、阈值滚落都随 L 变），所以按沟道长度逐点提取成 ``geo`` 表，
引擎按 L 插值；拟合区域取模拟设计常用的过驱动 0.1 – 0.8 V、饱和区。每一步的拟合误差写进工艺卡的 ``notes``，
用的时候心里有数：这张卡用于方案探索和手算对照，最终数字以 Spectre 复核为准。

每个沟道长度做的试验（宽管 W = 10 µm，nf = 1，避免窄宽效应）：

* Id–Vg（Vds = VDD/2，Vsb = 0）→ Vth0、kp、θ：对 log Id 和 log gm 同时最小二乘，Id = ½·kp·(W/L)·Vov²·(1 + λVds)/(1 + θ·Vov)；
* Id–Vd（两个 Vg）→ λ：Vds = VDD/2 处的本地斜率 (dId/dVds)/Id；
* 体效应（Vsb = 0 … 1.2 V）→ γ、φ：Vth(Vsb) = Vth0 + γ(√(φ+Vsb) − √φ)；
* 工作点（Vov ≈ 0.4 V，Vds = VDD/2）→ Cgs/Cgd/Cgb → cgso/cgdo/cgbo（本征部分按 (2/3)·Cox·W·L 扣掉）；
* 噪声（同一工作点）→ 热噪声系数 γn、闪烁系数 kf（引擎形式 kf·gm²/(W·L·Cox·f)）；
* 结电容（只在一个 L 上，带 PDK 默认的 ad/as/pd/ps）→ cj、mj。

用法：``python -m cmoslab.calibrate``（或 :func:`calibrate`），结果写到 ``process/smic018_tt.json``。
"""
from __future__ import annotations

import math
import os
import re
import tarfile
import tempfile
import time
from dataclasses import dataclass, field

import numpy as np

from . import process as P
from . import spectre as SP
from . import vmware as VM
from .process import EPS_OX, KB, MosModel, Process

L_LIST_UM = (0.18, 0.2, 0.25, 0.3, 0.4, 0.5, 0.75, 1.0, 1.5, 2.0)
W_CAL = 10e-6
DMCGR, DMCIR = 0.27e-6, 0.27e-6                       # PDK n18_ckt / p18_ckt 的扩散区默认尺寸


def _fmt_l(x: float) -> str:
    """把一个数（µm 或 V）变成文件名里的标签：0.5 → 0p5。"""
    return ("%g" % x).replace(".", "p").replace("-", "m")


def _v(x: float) -> str:
    return repr(float(x))


def pdk_geometry(w: float, nf: float = 1.0) -> dict:
    """PDK 子电路（n18_ckt / p18_ckt）给裸模型补的结面积、周长和源漏方块数。"""
    return {"ad": (nf * DMCGR + DMCIR) * w / nf, "as": (nf * DMCGR + DMCIR) * w / nf,
            "pd": 2.0 * (nf * DMCGR + DMCIR) + (nf + 1.0) * w / nf, "ps": 2.0 * (nf * DMCGR + DMCIR) + (nf + 1.0) * w / nf,
            "nrd": DMCGR / w, "nrs": DMCGR / w}


# ---------------------------------------------------------------- 试验网表
def decks(type_: str, model: str, cfg: dict, l_list=L_LIST_UM, w: float = W_CAL, vovs=(0.3, 0.5), op_vovs=(0.25, 0.4),
          vsb_list=(0.25, 0.5, 0.9, 1.2), vth_guess=0.45) -> dict:
    """生成全部单管试验网表 {名字: 文本}。

    电压都按幅值给：cvg = |Vgs|，cvd = |Vds|，vsb = |Vsb|。NMOS 源/体接地；PMOS 体接 VDD，源在 VDD 下方 vsb 处，
    漏在 VDD 下方 cvd 处，栅在 VDD 下方 cvg 处。Spectre 的 dc 扫参只认设计变量，所以源值写成 cvg / cvd。
    """
    vdd = float(cfg.get("vdd", 1.8))
    pmos = type_ == "pmos"
    out = {}
    head = ["simulator lang=spectre", "global 0"]
    for sec in cfg.get("model_sections") or ["tt"]:
        head.append(f'include "{cfg["model_lib"]}" section={sec}')
    head = "\n".join(head) + "\n"
    nl = "\n"

    def inst(l, geo=False):
        s_ = f"M1 (d g s {'vdd' if pmos else '0'}) {model} w={_v(w)} l={_v(l * 1e-6)} nf=1"
        if geo:
            gd = pdk_geometry(w)
            s_ += (f" ad={_v(gd['ad'])} as={_v(gd['as'])} pd={_v(gd['pd'])} ps={_v(gd['ps'])}"
                   f" nrd={_v(gd['nrd'])} nrs={_v(gd['nrs'])}")
        return s_

    def srcs(vg, vd, vsb: float, vd_node="d") -> list:
        """固定偏置：给了数值就把 cvg / cvd 定成这个值；None 表示这个源要被扫（参数留给 dc param=，初值取 0）。"""
        L = ["parameters " + f"cvg={_v(0.0 if vg is None else vg)} cvd={_v(0.0 if vd is None else vd)}"]
        if pmos:
            L += [f"VDD (vdd 0) vsource dc={_v(vdd)}", f"VG (g 0) vsource dc={_v(vdd)}-cvg", f"VS (s vdd) vsource dc={_v(-vsb)}",
                  f"VD ({vd_node} vdd) vsource dc=-cvd"]
        else:
            L += ["VG (g 0) vsource dc=cvg", f"VS (s 0) vsource dc={_v(vsb)}", f"VD ({vd_node} 0) vsource dc=cvd"]
        return L

    op_tail = "dcOp dc oppoint=rawfile" + nl + "dcOpInfo info what=oppoint where=rawfile" + nl
    t = "p" if pmos else "n"
    for l in l_list:
        tag = _fmt_l(l)
        m = inst(l)
        # Id–Vg：Vds = VDD/2（典型模拟工作点），Vsb = 0，扫 cvg
        out[f"{t}_idvg_{tag}"] = head + nl.join(srcs(None, vdd / 2.0, 0.0)) + nl + m + nl + \
            f"sw dc param=cvg start=0 stop={_v(vdd)} step=0.005" + nl
        # Id–Vd：两个过驱动，扫 cvd
        for k, vov in enumerate(vovs):
            out[f"{t}_idvd_{tag}_{k}"] = head + nl.join(srcs(vth_guess + vov, None, 0.0)) + nl + m + nl + \
                f"sw dc param=cvd start=0 stop={_v(vdd)} step=0.005" + nl
        # 工作点：电容、gm、gds（Vds = VDD/2）
        for k, vov in enumerate(op_vovs):
            out[f"{t}_op_{tag}_{k}"] = head + nl.join(srcs(vth_guess + vov, vdd / 2.0, 0.0)) + nl + m + nl + op_tail
        # 体效应
        for vsb in vsb_list:
            out[f"{t}_body_{tag}_{_fmt_l(round(vsb, 2))}"] = head + nl.join(srcs(vth_guess + op_vovs[-1], vdd, vsb)) + nl + m + nl + op_tail
        # 噪声：漏极经 1 Ω 接理想电压源，器件噪声块 = 电流谱密度 A²/Hz
        out[f"{t}_noise_{tag}"] = head + nl.join(srcs(vth_guess + op_vovs[-1], vdd / 2.0, 0.0, vd_node="vx")) + nl + \
            "R1 (vx d) resistor r=1" + nl + m + nl + "dcOp dc oppoint=rawfile" + nl + "noiseOp (d 0) noise start=1 stop=1e3 dec=1" + nl
    # 结电容：只在一个 L 上，带 PDK 默认面积/周长，两个反偏电压
    l0 = l_list[len(l_list) // 2]
    for k, vr in enumerate((vdd / 2.0, vdd - 0.2)):
        out[f"{t}_cj_{k}"] = head + nl.join(srcs(vth_guess + 0.4, vr, 0.0)) + nl + inst(l0, geo=True) + nl + op_tail
    return out


def run_decks(files: dict, tag: str = "cal", vm=None, jobs: int = 4, host_dir: str | None = None) -> str:
    """把一批网表放进虚拟机并行跑完，取回结果目录（每个网表一个 ``<名字>.raw``）。"""
    vm = vm or VM.Vmware()
    vm.ensure_running()
    gdir = f"{vm.guest_dir}/{tag}"
    host_dir = host_dir or os.path.join(os.environ.get("CMOSLAB_OUT", os.path.join(os.getcwd(), "out")), "spectre", tag)
    base = f"cml_decks_{tag}_{int(time.time())}"        # 别叫 cmoslab_*.tgz：shell() 开头会清掉 /tmp 里这个名字的包
    tgz = os.path.join(tempfile.gettempdir(), base + ".tgz")
    with tarfile.open(tgz, "w:gz") as t:
        for name, text in files.items():
            p = os.path.join(tempfile.gettempdir(), f"cmoslab_{name}.scs")
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            t.add(p, arcname=f"{name}.scs")
            os.remove(p)
    try:
        vm.copy_to(tgz, f"/tmp/{base}.tgz")
        rc, log = vm.shell(f'rm -rf "{gdir}" && mkdir -p "{gdir}" && tar xzf "/tmp/{base}.tgz" -C "{gdir}" && rm -f "/tmp/{base}.tgz" && echo UNPACK_OK',
                           workdir="/tmp")
        if "UNPACK_OK" not in log:
            raise VM.VmError(f"网表包解不开：{log[-300:]}")
    finally:
        if os.path.exists(tgz):
            os.remove(tgz)
    names = list(files)
    lines = [f'cd "{gdir}" || exit 1']
    for i in range(0, len(names), jobs):
        for n in names[i:i + jobs]:
            lines.append(f'mkdir -p {n}.raw && (spectre {n}.scs -format psfascii -raw {n}.raw > {n}.raw/spectre.log 2>&1; echo "{n} rc=$?") &')
        lines.append("wait")
    lines.append("echo ALL_DONE")
    rc, log = vm.shell("\n".join(lines), workdir=vm.guest_dir)
    bad = [x for x in re.findall(r"(\S+) rc=(\d+)", log) if x[1] != "0"]
    vm.pull_dir(gdir, host_dir)
    if bad or "ALL_DONE" not in log:
        raise VM.VmError(f"有 {len(bad)} 个试验失败：{[b[0] for b in bad][:10]}；日志末尾：{log[-400:]}")
    return host_dir


# ---------------------------------------------------------------- 解析
def _psf(d: str, suffix: str) -> dict:
    if not os.path.isdir(d):
        return {}
    for fn in sorted(os.listdir(d)):
        if fn.lower().endswith(suffix):
            ps = SP.parse_psf(os.path.join(d, fn))
            if ps:
                return {**ps["data"], "_sweep": ps["sweep"]}
    return {}


def _sweep(d: str, param: str) -> tuple:
    """扫参文件 → (自变量, 漏极电流幅值)。"""
    data = _psf(d, ".dc")
    key = next((k for k in data if k.lower().startswith("vd")), None)
    x = np.abs(np.asarray(data.get(param, []), float))
    y = np.abs(np.asarray(data[key], float)) if key else np.zeros(0)
    n = min(x.size, y.size)
    return x[:n], y[:n]


def _op(d: str, dev: str = "M1") -> dict:
    if not os.path.isdir(d):
        return {}
    for fn in sorted(os.listdir(d)):
        if fn.lower().endswith(".info"):
            op = SP.parse_opinfo(os.path.join(d, fn)).get(dev, {})
            if op:
                return op
    return {}


def noise_blocks(path: str, dev: str = "M1") -> list:
    """噪声 PSF 里器件块的全部字段 → [(freq, {字段名: 值})]。字段名取自 TYPE 段里 MOS 那个 STRUCT
    （bsim4：rd rs rgbi rb… id igs igd igb fn total；mos1：rd rs id fn total）。"""
    try:
        txt = open(path, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        return []
    if "VALUE" not in txt:
        return []
    iv = txt.index("VALUE")
    names, cur, depth = None, None, 0
    for ln in txt[:iv]:
        s_ = ln.strip()
        m = SP._LINE.match(ln)
        if m and s_.endswith("STRUCT(") and cur is None:
            cur, depth, cur_names = m.group(1), 1, []
            continue
        if cur is not None:
            depth += s_.count("(") - s_.count(")")
            if m and depth >= 1 and "FLOAT" in s_:
                cur_names.append(m.group(1))
            if depth <= 0:
                if "id" in cur_names and "total" in cur_names and (names is None or len(cur_names) > len(names)):
                    names = cur_names
                cur = None
    if not names:
        return []
    out, freq, i = [], None, iv + 1
    while i < len(txt):
        ln = txt[i]
        i += 1
        if ln.startswith("END"):
            break
        m = SP._LINE.match(ln)
        if not m:
            continue
        key, rest = m.group(1), m.group(2).strip()
        if key == "freq":
            try:
                freq = float(rest)
            except ValueError:
                freq = None
            continue
        if key.lower() == dev.lower() and rest == "(" and freq is not None:
            vals = []
            while i < len(txt):
                s_ = txt[i].strip()
                i += 1
                if s_.startswith(")"):
                    break
                try:
                    vals.append(float(s_))
                except ValueError:
                    pass
            out.append((freq, {n: abs(v) for n, v in zip(names, vals)}))
    return out


def _noise(d: str, dev: str = "M1") -> dict:
    """→ {"th": 沟道热噪声 A²/Hz（各频率平均）, "fn": 闪烁噪声 @1 Hz A²/Hz}。"""
    empty = {"th": float("nan"), "fn": float("nan")}
    if not os.path.isdir(d):
        return empty
    for fn in sorted(os.listdir(d)):
        if fn.lower().endswith(".noise"):
            blocks = noise_blocks(os.path.join(d, fn), dev)
            if not blocks:
                return empty
            th = [b["id"] for _, b in blocks if "id" in b]
            f1 = [b.get("fn", float("nan")) for f, b in blocks if f <= 1.5]
            return {"th": float(np.mean(th)) if th else float("nan"), "fn": float(f1[0]) if f1 else float("nan")}
    return empty


# ---------------------------------------------------------------- 拟合
def _ls(fun, p0, bounds):
    """有界最小二乘：有 scipy 用 scipy，没有就坐标下降。返回 (参数, 残差 rms)。"""
    p0 = np.array(p0, float)
    lo, hi = np.array(bounds[0], float), np.array(bounds[1], float)
    p0 = np.minimum(np.maximum(p0, lo + 1e-12), hi - 1e-12)
    try:
        from scipy.optimize import least_squares
        r = least_squares(fun, p0, bounds=(lo, hi), xtol=1e-12, ftol=1e-12, max_nfev=2000)
        return np.asarray(r.x, float), float(np.sqrt(np.mean(np.asarray(r.fun) ** 2)))
    except ImportError:
        p, f0 = p0.copy(), float(np.sum(np.square(fun(p0))))
        for _ in range(300):
            improved = False
            for i in range(p.size):
                for scale in (0.3, 0.1, 0.03, 0.01):
                    for sgn in (1, -1):
                        q = p.copy()
                        q[i] = min(max(p[i] + sgn * scale * (hi[i] - lo[i]), lo[i]), hi[i])
                        fq = float(np.sum(np.square(fun(q))))
                        if fq < f0 * (1 - 1e-10):
                            p, f0, improved = q, fq, True
            if not improved:
                break
        return p, math.sqrt(f0 / max(len(fun(p)), 1))


def _smooth_gm(x: np.ndarray, y: np.ndarray, n: int = 7) -> np.ndarray:
    """Id–Vg 曲线的数值导数（Savitzky–Golay，二次，窗口 n 点）。"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    n = min(n, (x.size // 2) * 2 - 1)
    try:
        from scipy.signal import savgol_filter
        return savgol_filter(y, n, 2, deriv=1, delta=float(np.median(np.diff(x))))
    except ImportError:
        return np.gradient(y, x)


def fit_idvg(vg: np.ndarray, id_: np.ndarray, w: float, l: float, vth_guess: float, w_gm: float = 2.0) -> dict:
    """饱和区 Id–Vg（Vds = VDD/2）→ Vth0、k = kp·(W/L)·(1 + λVds)、θ。

    同时对 log Id 和 log gm（曲线的数值导数）做最小二乘，过驱动取 0.1 – 0.6 V（模拟设计的常用区）：
    小信号设计里 gm 比 Id 更要紧，gm 的权重取 2。(1 + λVds) 是常数，并进 k 里，之后由 Id–Vd 的 λ 分开。
    """
    kp0 = 2.7e-4 if vth_guess < 0.47 else 7e-5
    gm = _smooth_gm(vg, id_)
    p, rms = np.array([vth_guess, kp0 * w / l, 0.3]), float("nan")
    for _ in range(2):
        m = (vg >= p[0] + 0.1) & (vg <= p[0] + 0.6) & (id_ > 0) & (gm > 0)
        if m.sum() < 10:
            break
        x, yi, yg = vg[m], id_[m], gm[m]

        def resid(q, x=x, yi=yi, yg=yg):
            vov = np.maximum(x - q[0], 0.0)
            id_m = 0.5 * q[1] * vov ** 2 / (1.0 + q[2] * vov)
            gm_m = q[1] * vov / (1.0 + q[2] * vov) ** 2
            return np.concatenate([np.log(np.maximum(id_m, 1e-30)) - np.log(yi),
                                   w_gm * (np.log(np.maximum(gm_m, 1e-30)) - np.log(yg))])

        p, rms = _ls(resid, p, ([0.05, 1e-9, 0.0], [1.2, 1e3, 6.0]))
    vov = np.maximum(vg - p[0], 0.0)
    model = 0.5 * p[1] * vov ** 2 / (1.0 + p[2] * vov)
    m = (vg >= p[0] + 0.1) & (vg <= p[0] + 0.8) & (id_ > 0)
    rel = float(np.max(np.abs(model[m] / id_[m] - 1.0))) if m.any() else float("nan")
    return {"vth0": float(p[0]), "k": float(p[1]), "theta": float(p[2]), "rms_log": rms, "max_rel": rel}


def fit_lambda(vd: np.ndarray, id_: np.ndarray, vds_ref: float) -> float:
    """饱和区 Vds = vds_ref（典型模拟工作点 VDD/2）处的本地沟道长度调制系数：λ = (dId/dVds)/Id，斜率取 ±50 mV 窗口。"""
    vd, id_ = np.asarray(vd, float), np.asarray(id_, float)
    if vd.size < 40:
        return float("nan")
    k = int(np.argmin(np.abs(vd - vds_ref)))
    win = slice(max(k - 10, 0), min(k + 11, vd.size))
    if id_[k] <= 0:
        return float("nan")
    b = float(np.polyfit(vd[win], id_[win], 1)[0])
    return b / float(id_[k])


def fit_body(vsb: np.ndarray, vth: np.ndarray) -> dict:
    def resid(q):
        return q[0] + q[1] * (np.sqrt(np.maximum(q[2] + vsb, 1e-6)) - np.sqrt(q[2])) - vth
    p, rms = _ls(resid, [float(vth[0]), 0.5, 0.8], ([0.0, 0.0, 0.3], [1.2, 2.0, 1.6]))
    return {"vth0": float(p[0]), "gamma": float(p[1]), "phi": float(p[2]), "rms_mv": rms * 1e3}


def fit_junction(vr: list, c: list, ad: float) -> dict:
    """Cj(Vr) = C0·(1 + Vr/pb)^(−mj)：两个点解出 C0 和 mj（pb 固定 0.9 V），侧壁并进面积项。"""
    pb = 0.9
    if len(vr) < 2 or min(c) <= 0:
        return {"cj": 0.0, "mj": 0.5, "pb": pb}
    mj = math.log(c[1] / c[0]) / math.log((1.0 + vr[0] / pb) / (1.0 + vr[1] / pb))
    c0 = c[0] / (1.0 + vr[0] / pb) ** (-mj)
    return {"cj": c0 / ad, "mj": mj, "pb": pb, "c0": c0}


def fit_cox_cgs(L: np.ndarray, cgs: np.ndarray, w: float, cox_nom: float) -> tuple:
    """Cgs(L) = (2/3)·Cox_eff·W·L + cgso·W → (Cox_eff, cgso)。BSIM4 的本征 Cgs 比 2/3·Cox·W·L 小
    （多晶硅耗尽、量子效应、电荷厚度模型），所以有效 Cox 要从电容反推，不能直接用 tox。"""
    A = np.column_stack([2.0 / 3.0 * w * L, np.full(L.size, w)])
    sol, *_ = np.linalg.lstsq(A, cgs, rcond=None)
    return float(min(max(sol[0], 0.25 * cox_nom), 1.05 * cox_nom)), float(max(sol[1], 0.0))


# ---------------------------------------------------------------- 主流程
@dataclass
class CalRow:
    l_um: float
    vth0: float
    kp: float
    theta: float
    lam: float
    cgso: float
    cgdo: float
    cgbo: float
    nfac: float
    kf: float
    idvg_max_rel: float
    gm_rel: float = float("nan")
    gds_rel: float = float("nan")


@dataclass
class CalResult:
    type: str
    gamma: float
    phi: float
    junction: dict
    rows: list = field(default_factory=list)
    cox: float = 0.0
    raw_dir: str = ""
    elapsed: float = 0.0

    def table(self) -> str:
        j = self.junction
        rows = [f"  [{self.type}]  γ={self.gamma:.3f} √V  φ={self.phi:.3f} V  Cox(有效)={self.cox * 1e3:.2f} mF/m²  "
                f"结电容 cj={j.get('cj', 0):.3e} F/m² mj={j.get('mj', 0):.3f}" + (f"（{len(j.get('vr', []))} 点）" if j.get("vr") else "（无数据）"),
                f"  {'L(µm)':>5} {'Vth0':>6} {'kp(µA/V²)':>9} {'θ':>5} {'λ':>6} {'cgso':>6} {'cgdo':>6} {'cgbo':>6} {'γn':>5} {'kf':>9} {'IdVg误差':>8} {'gm误差':>7} {'gds误差':>8}"]
        for r in self.rows:
            rows.append(f"  {r.l_um:5.2f} {r.vth0:6.3f} {r.kp * 1e6:9.1f} {r.theta:5.2f} {r.lam:6.3f} {r.cgso * 1e10:6.2f} {r.cgdo * 1e10:6.2f} "
                        f"{r.cgbo * 1e10:6.2f} {r.nfac:5.2f} {r.kf:9.2e} {r.idvg_max_rel * 100:7.1f}% "
                        f"{(r.gm_rel * 100 if r.gm_rel == r.gm_rel else float('nan')):6.1f}% {(r.gds_rel * 100 if r.gds_rel == r.gds_rel else float('nan')):7.1f}%")
        rows.append("  （cgso/cgdo/cgbo 单位 1e-10 F/m；IdVg误差 = 过驱动 0.1–0.8 V 内 Id 的最大相对误差；gm/gds 误差在 Vov≈0.4 V、Vds=VDD/2）")
        return "\n".join(rows)


def calibrate_type(type_: str, cfg: dict, l_list=L_LIST_UM, w: float = W_CAL, vm=None, tag: str | None = None,
                   host_dir: str | None = None, jobs: int = 4, rerun: bool = True) -> CalResult:
    t0 = time.time()
    model = cfg.get("nmos" if type_ == "nmos" else "pmos", "n18" if type_ == "nmos" else "p18")
    vdd = float(cfg.get("vdd", 1.8))
    vth_guess = 0.45 if type_ == "nmos" else 0.48
    tag = tag or f"cal_{type_}"
    if rerun:
        d = run_decks(decks(type_, model, cfg, l_list=l_list, w=w, vth_guess=vth_guess), tag=tag, vm=vm, jobs=jobs, host_dir=host_dir)
    else:
        d = host_dir or os.path.join(os.getcwd(), "out", "spectre", tag)
    cox_nom = float(cfg.get("cox") or EPS_OX / float(cfg.get("tox", 4.2e-9)))
    kT = KB * (273.15 + 27.0)
    t = "p" if type_ == "pmos" else "n"
    vsb_all, vth_all, vr, cj = [], [], [], []
    raw = []
    for l in l_list:
        lt = _fmt_l(l)
        L = l * 1e-6
        x, y = _sweep(os.path.join(d, f"{t}_idvg_{lt}.raw"), "cvg")
        order = np.argsort(x)
        f = fit_idvg(x[order], y[order], w, L, vth_guess)
        lams = []
        for k in (0, 1):
            xd, yd = _sweep(os.path.join(d, f"{t}_idvd_{lt}_{k}.raw"), "cvd")
            od = np.argsort(xd)
            lam = fit_lambda(xd[od], yd[od], vdd / 2.0)
            if lam == lam and lam > 0:
                lams.append(lam)
        lam = float(np.mean(lams)) if lams else 0.05
        kp = f["k"] / (w / L) / (1.0 + lam * vdd / 2.0)          # k 里含 (1 + λ·Vds)，Vds = VDD/2
        op = _op(os.path.join(d, f"{t}_op_{lt}_1.raw"))
        gm_rel = gds_rel = float("nan")
        if op.get("gm"):
            vov = abs(op["vgs"]) - abs(op["vth"])
            gm_rel = kp * (w / L) * vov * (1.0 + lam * abs(op["vds"])) / (1.0 + f["theta"] * vov) ** 2 / abs(op["gm"]) - 1.0
            if op.get("gds"):
                gds_rel = 0.5 * kp * (w / L) * vov ** 2 * lam / (1.0 + f["theta"] * vov) / abs(op["gds"]) - 1.0
        nz = _noise(os.path.join(d, f"{t}_noise_{lt}.raw"))
        gm = abs(op.get("gm", 0.0))
        nfac = nz["th"] / (4.0 * kT * gm) if (gm and nz["th"] == nz["th"]) else 2.0 / 3.0
        raw.append({"l_um": l, "L": L, "vth0": f["vth0"], "kp": kp, "theta": f["theta"], "lam": lam, "cgs": abs(op.get("cgs", 0.0)),
                    "cgdo": abs(op.get("cgd", 0.0)) / w, "cgbo": abs(op.get("cgb", 0.0)) / w, "nfac": nfac, "s_fn": nz["fn"], "gm": gm,
                    "idvg_max_rel": f["max_rel"], "gm_rel": gm_rel, "gds_rel": gds_rel})
        # 体效应：Vsb = 0 取工作点那一点
        if op.get("vth") is not None:
            vsb_all.append(0.0)
            vth_all.append(abs(op["vth"]))
        for vsb in (0.25, 0.5, 0.9, 1.2):
            o = _op(os.path.join(d, f"{t}_body_{lt}_{_fmt_l(round(vsb, 2))}.raw"))
            if o.get("vth") is not None:
                vsb_all.append(vsb)
                vth_all.append(abs(o["vth"]))
    for k, v in enumerate((vdd / 2.0, vdd - 0.2)):
        o = _op(os.path.join(d, f"{t}_cj_{k}.raw"))
        if o.get("cjd") is not None:
            vr.append(v)
            cj.append(abs(o["cjd"]))
    # 有效 Cox 与交叠电容：用较长的几个 L 拟合（短沟道的本征 Cgs 还会被速度饱和压低）
    long = [r for r in raw if r["l_um"] >= 0.4 and r["cgs"] > 0] or [r for r in raw if r["cgs"] > 0]
    if len(long) >= 2:
        cox_eff, _ = fit_cox_cgs(np.array([r["L"] for r in long]), np.array([r["cgs"] for r in long]), w, cox_nom)
    else:
        cox_eff = cox_nom
    res = CalResult(type=type_, gamma=float("nan"), phi=float("nan"), junction={}, cox=cox_eff, raw_dir=d)
    for r in raw:
        cgso = max((r["cgs"] - 2.0 / 3.0 * cox_eff * w * r["L"]) / w, 0.0)
        kf = r["s_fn"] * w * r["L"] * cox_eff / r["gm"] ** 2 if (r["gm"] and r["s_fn"] == r["s_fn"]) else 0.0
        res.rows.append(CalRow(l_um=r["l_um"], vth0=r["vth0"], kp=r["kp"], theta=r["theta"], lam=r["lam"], cgso=cgso, cgdo=r["cgdo"],
                               cgbo=r["cgbo"], nfac=r["nfac"], kf=kf, idvg_max_rel=r["idvg_max_rel"], gm_rel=r["gm_rel"], gds_rel=r["gds_rel"]))
    if len(vsb_all) >= 4:
        b = fit_body(np.array(vsb_all), np.array(vth_all))
        res.gamma, res.phi = b["gamma"], b["phi"]
        res.junction["fit_rms_mv"] = b["rms_mv"]
    res.junction.update(fit_junction(vr, cj, pdk_geometry(w)["ad"]), vr=vr, c=cj)
    res.elapsed = time.time() - t0
    return res


def build_process(results: list, cfg: dict, name: str = "smic018_tt") -> Process:
    """把两种管子的提取结果拼成工艺卡：公共参数放顶层，随 L 变的放 ``geo`` 表。"""
    vdd = float(cfg.get("vdd", 1.8))
    models, notes = {}, []
    for r in results:
        pmos = r.type == "pmos"
        rows = sorted(r.rows, key=lambda x: x.l_um)
        geo = [{"l": x.l_um * 1e-6, "vth0": x.vth0, "kp": x.kp, "lam": x.lam, "theta": x.theta, "cgso": x.cgso, "cgdo": x.cgdo,
                "cgbo": x.cgbo, "nfac": x.nfac, "kf": x.kf} for x in rows]
        mid = rows[len(rows) // 2]
        gd = pdk_geometry(W_CAL)
        j = r.junction
        models["p" if pmos else "n"] = MosModel(
            vth0=mid.vth0, kp=mid.kp, gamma=r.gamma, phi=r.phi, lam=mid.lam, cox=r.cox, lam_l=0.0, theta=mid.theta,
            cgso=mid.cgso, cgdo=mid.cgdo, cgbo=mid.cgbo, cj=j.get("cj", 0.0), mj=j.get("mj", 0.5), pb=j.get("pb", 0.9),
            cjsw=0.0, mjsw=0.33, ad_w=gd["ad"] / W_CAL, as_w=gd["as"] / W_CAL, pd_w=gd["pd"] / W_CAL, ps_w=gd["ps"] / W_CAL,
            kf=mid.kf, af=1.0, nfac=mid.nfac, geo=geo)
        worst = max(x.idvg_max_rel for x in rows)
        gm_s = "，".join(f"L={x.l_um:g}µ {x.gm_rel * 100:+.0f}%" for x in rows if x.gm_rel == x.gm_rel)
        notes.append(f"{'PMOS' if pmos else 'NMOS'} {cfg.get('pmos' if pmos else 'nmos')}：Id–Vg 拟合（Vov 0.1–0.6 V，Vds = VDD/2）在 0.1–0.8 V 内的最大相对误差 "
                     f"{worst * 100:.0f}%；gm 误差（Vov≈0.4 V、Vds=VDD/2）{gm_s}；体效应拟合 rms {j.get('fit_rms_mv', float('nan')):.1f} mV")
    return Process(name=name, title=f"SMIC 0.18 µm tt（Spectre 校准，{time.strftime('%Y-%m-%d')}）", vdd=vdd, lmin=0.18e-6,
                   n=models["n"], p=models["p"], aliases={"n18": "nmos", "p18": "pmos", "nmos": "nmos", "pmos": "pmos"},
                   source="spectre-calibrated", tech="smic018",
                   notes=["按沟道长度逐点提取（geo 表，引擎按 log L 插值），宽管 W = 10 µm、nf = 1，未含窄宽效应与源漏电阻；"
                          "过驱动 < 0.1 V（弱反型）和线性区深处的误差会明显变大。"] + notes)


def calibrate(cfg: dict | None = None, types=("nmos", "pmos"), l_list=L_LIST_UM, vm=None, jobs: int = 4,
              save: bool = True, verbose: bool = True) -> Process:
    cfg = {**VM.DEFAULTS, **(cfg or VM.load_config())}
    vm = vm or VM.Vmware()
    results = []
    for t in types:
        r = calibrate_type(t, cfg, l_list=l_list, vm=vm, jobs=jobs)
        if verbose:
            print(r.table())
            print(f"  用时 {r.elapsed:.0f} s，结果目录 {r.raw_dir}")
        results.append(r)
    proc = build_process(results, cfg)
    if save:
        os.makedirs(P.PROCESS_DIR, exist_ok=True)
        path = os.path.join(P.PROCESS_DIR, f"{proc.name}.json")
        proc.save(path)
        if verbose:
            print("已写入", path)
    return proc


if __name__ == "__main__":
    import argparse
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="用虚拟机里的 Spectre 提取 PDK 参数，生成引擎工艺卡")
    ap.add_argument("--types", default="nmos,pmos")
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--l", default="", help="沟道长度列表（µm，逗号分隔），默认 10 个")
    a = ap.parse_args()
    ls = tuple(float(x) for x in a.l.split(",")) if a.l else L_LIST_UM
    calibrate(types=tuple(x.strip() for x in a.types.split(",")), l_list=ls, jobs=a.jobs)
