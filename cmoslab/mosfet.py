"""MOS 一级模型（Shichman–Hodges）的连续实现：电流、端子电导、Meyer 电容、结电容、噪声。

坐标约定
--------
公式都在“有效源”坐标系里写，vgs、vds、vsb 取使器件正向导通的幅值：

* NMOS：vgs = vg − vs，vds = vd − vs，vsb = vs − vb。
* PMOS：四个端子电压先全部取负，按 NMOS 计算，漏电流再取负号回到真实方向。
* vds < 0 时交换源漏（一级模型里器件是对称的）。

电流在三个区域的交界处连续且一阶可导：线性区和饱和区都乘 (1 + λ·Vds)。
端子电导直接给出 Jacob：i_d 对 (vg, vd, vs, vb) 的四个偏导，四者之和恒为 0，
所以直流牛顿法和小信号矩阵用的是同一组数。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from .process import KB, Q_E, MosModel

REGION_CN = {"cutoff": "截止", "triode": "线性", "saturation": "饱和"}


@dataclass
class MosOp:
    """一只管子在某组端子电压下的工作点。电压、电流都存幅值（PMOS 也为正），另存端子坐标的符号量。"""
    name: str
    type: str
    vd: float
    vg: float
    vs: float
    vb: float
    vgs: float = 0.0        # |Vgs|
    vds: float = 0.0        # |Vds|（有效源坐标）
    vsb: float = 0.0        # |Vsb|（有效源坐标）
    vth: float = 0.0        # 含体效应的阈值电压幅值
    vov: float = 0.0        # 过驱动 = |Vgs| − Vth（截止区为负）
    id: float = 0.0         # 漏电流幅值
    id_signed: float = 0.0  # 真实方向的漏电流（流入漏极为正），KCL 用它
    region: str = "cutoff"  # cutoff / triode / saturation
    reverse: bool = False   # 真实漏极电位低于源极（源漏互换）
    sat_margin: float = 0.0 # |Vds| − Vov
    gm: float = 0.0
    gds: float = 0.0
    gmb: float = 0.0
    beta: float = 0.0
    lam: float = 0.0
    weff: float = 0.0
    leff: float = 0.0
    jac: tuple = field(default=(0.0, 0.0, 0.0, 0.0))   # ∂i_d/∂(vg, vd, vs, vb)
    cgs: float = 0.0
    cgd: float = 0.0
    cgb: float = 0.0
    cdb: float = 0.0
    csb: float = 0.0
    sn_th: float = 0.0      # 热噪声电流功率谱 A²/Hz
    sn_fl: float = 0.0      # 闪烁噪声电流功率谱 A²/Hz @1 Hz
    vdsat: float = 0.0

    @property
    def r0(self) -> float:
        return (1.0 / self.gds) if self.gds > 0 else float("inf")

    @property
    def gain(self) -> float:
        return self.gm * self.r0

    @property
    def ft(self) -> float:
        return self.gm / (2.0 * math.pi * (self.cgs + self.cgd)) if (self.cgs + self.cgd) > 0 else float("inf")

    @property
    def region_cn(self) -> str:
        return REGION_CN.get(self.region, self.region)

    def to_dict(self) -> dict:
        return {
            "name": self.name, "type": self.type, "region": self.region, "region_cn": self.region_cn,
            "reverse": self.reverse, "vgs": self.vgs, "vds": self.vds, "vsb": self.vsb, "vth": self.vth,
            "vov": self.vov, "vdsat": self.vdsat, "id": self.id, "sat_margin": self.sat_margin,
            "gm": self.gm, "gds": self.gds, "gmb": self.gmb, "r0": self.r0 if math.isfinite(self.r0) else None,
            "gain": self.gain, "beta": self.beta, "lam": self.lam,
            "cgs": self.cgs, "cgd": self.cgd, "cgb": self.cgb, "cdb": self.cdb, "csb": self.csb,
            "ft": self.ft if math.isfinite(self.ft) else None,
            "sn_th": self.sn_th, "sn_fl": self.sn_fl,
            "vd": self.vd, "vg": self.vg, "vs": self.vs, "vb": self.vb,
        }


def vth_body(m: MosModel, vsb: float) -> tuple[float, float]:
    """阈值电压（含体效应）及其对 vsb 的导数。体结正偏超过 0.5·φ 时按同斜率线性外推，
    保证函数与导数一致（牛顿法靠这一点收敛）。"""
    x = m.phi + max(vsb, -0.5 * m.phi)
    sq = math.sqrt(x)
    dvt = m.gamma / (2.0 * sq)
    return m.vth0 + m.gamma * (sq - math.sqrt(m.phi)) + min(vsb + 0.5 * m.phi, 0.0) * dvt, dvt


def _core(beta: float, lam: float, theta: float, vgs: float, vds: float, vth: float, dvth: float):
    """有效源坐标下的电流及其对 vgs、vds、vsb 的偏导。返回 (id, gm, gds, did_dvsb, vov)。"""
    a = vgs - vth
    if a <= 0.0:
        return 0.0, 0.0, 0.0, 0.0, a
    t = 1.0 + theta * a
    if vds >= a:                                   # 饱和
        q, dq_da, dq_dvds = 0.5 * a * a, a, 0.0
    else:                                          # 线性
        q, dq_da, dq_dvds = a * vds - 0.5 * vds * vds, vds, a - vds
    g = 1.0 + lam * vds
    gm = beta * g * (dq_da / t - q * theta / (t * t))
    gds = beta * (dq_dvds / t * g + q / t * lam)
    return beta * q / t * g, gm, gds, -gm * dvth, a


def junction_cap(m: MosModel, area: float, perim: float, vj: float) -> float:
    """结电容 C = C0·(1 − vj/PB)^(−MJ)。``vj`` 是结电压（体减漏/源，正偏为正）：反偏越深电容越小；
    正偏超过 0.5·PB 时按 SPICE 的办法截住。"""
    x = 1.0 - min(vj, 0.5 * m.pb) / m.pb
    return area * m.cj * x ** (-m.mj) + perim * m.cjsw * x ** (-m.mjsw)


def geometry(m: MosModel, w: float, l: float, nf: float = 1.0, mult: float = 1.0) -> tuple[float, float, float]:
    """总栅宽、有效长度、有效 β 的几何因子 W/L。"""
    leff = max(l - 2.0 * m.ld, 0.05e-6)
    wt = w * max(nf, 1.0) * max(mult, 1.0)
    return wt, leff, wt / leff


def operate(m: MosModel, type_: str, w: float, l: float, vd: float, vg: float, vs: float, vb: float,
            nf: float = 1.0, mult: float = 1.0, ad=None, as_=None, pd=None, ps=None,
            temp_c: float = 27.0, smooth: float = 0.03, caps: bool = True) -> MosOp:
    """一只管子的完整工作点：电流、Jacobian、电容、噪声。``caps=False`` 时不算电容和噪声（直流迭代用不到）。"""
    sgn = -1.0 if type_ == "pmos" else 1.0
    V = (sgn * vd, sgn * vg, sgn * vs, sgn * vb)          # NMOS 坐标
    wt, leff, ratio = geometry(m, w, l, nf, mult)
    lam = m.lambda_at(l)
    beta = m.kp * ratio
    VD, VG, VS, VB = V
    reverse = VD < VS
    if not reverse:
        vgs, vds, vsb, vdb = VG - VS, VD - VS, VS - VB, VD - VB
        vth, dvth = vth_body(m, vsb)
        f, gm, gds, did_dvsb, a = _core(beta, lam, m.theta, vgs, vds, vth, dvth)
        gmb = -did_dvsb
        id_n = f
        jac = (gm, gds, -(gm + gds + gmb), gmb)
    else:
        vgs, vds, vsb, vdb = VG - VD, VS - VD, VD - VB, VS - VB
        vth, dvth = vth_body(m, vsb)
        f, gm, gds, did_dvsb, a = _core(beta, lam, m.theta, vgs, vds, vth, dvth)
        gmb = -did_dvsb
        id_n = -f
        jac = (-gm, gm + gds + gmb, -gds, -gmb)

    region = "cutoff" if a <= 0.0 else ("saturation" if vds >= a else "triode")
    op = MosOp(name="", type=type_, vd=vd, vg=vg, vs=vs, vb=vb, vgs=vgs, vds=vds, vsb=vsb, vth=vth, vov=a,
               id=abs(f), region=region, reverse=reverse, sat_margin=vds - a, gm=gm, gds=gds, gmb=gmb,
               beta=beta, lam=lam, weff=wt, leff=leff, jac=jac, vdsat=max(a, 0.0))

    op.id_signed = (-f if reverse else f) * sgn     # 真实方向：流入漏极为正（NMOS），PMOS 为负
    if not caps:
        return op

    # ---- 电容（Meyer 模型 + 交叠 + 结）----
    # Cgs = ∂QG/∂Vgs|Vgd，Cgd = ∂QG/∂Vgd|Vgs，QG = (2/3)CoxWL (a²+ab+b²)/(a+b)，a = Vov，b = a − Vds
    # 饱和 (b=0)：Cgs = 2/3 CoxWL，Cgd = 0；Vds=0 (b=a)：Cgs = Cgd = 1/2 CoxWL。两者之和恒等于 Cgg。
    cox_wl = m.cox * wt * leff
    z = a / smooth
    s = 0.0 if z < -40.0 else (1.0 if z > 40.0 else 1.0 / (1.0 + math.exp(-z)))
    cgs_i = cgd_i = 0.0
    if s > 0.0 and a > 0.0:
        b = max(a - vds, 0.0)
        den = (a + b) ** 2
        cgd_i = s * (2.0 / 3.0) * b * (2.0 * a + b) / den * cox_wl
        cgs_i = s * (2.0 / 3.0) * a * (a + 2.0 * b) / den * cox_wl
    cgb = (1.0 - s) * cox_wl + wt * m.cgbo
    cgs = cgs_i + wt * m.cgso
    cgd = cgd_i + wt * m.cgdo
    ad = m.ad_w * wt if ad is None else ad * max(mult, 1.0)
    as_ = m.as_w * wt if as_ is None else as_ * max(mult, 1.0)
    pd = m.pd_w * wt if pd is None else pd * max(mult, 1.0)
    ps = m.ps_w * wt if ps is None else ps * max(mult, 1.0)
    cdb = junction_cap(m, ad, pd, VB - VD)      # 结电压 = 体 − 漏（正偏为正；PMOS 坐标已镜像，同一个式子）
    csb = junction_cap(m, as_, ps, VB - VS)
    if reverse:                                  # 源漏互换：电容也跟着换回真实端子
        cgs, cgd = cgd, cgs
        cdb, csb = csb, cdb
    op.cgs, op.cgd, op.cgb, op.cdb, op.csb = cgs, cgd, cgb, cdb, csb

    # ---- 噪声 ----
    kT = KB * (273.15 + temp_c)
    sat = min(max(vds / a, 0.0), 1.0) if a > 0.0 else 1.0     # 饱和程度：线性区 0 → 饱和区 1
    op.sn_th = 4.0 * kT * (m.nfac * (gm + gmb) + gds * (1.0 - (1.0 - m.nfac) * sat))
    # 沟道热噪声（SPICE/Spectre 一级模型的形式）：饱和区 γ·(gm + gmb + gds)，线性区 γ·(gm + gmb) + gds；
    # 两区之间按饱和程度线性过渡，避免电容/噪声在 Vds = Vdsat 处跳变
    op.sn_fl = m.kf * gm * gm / (wt * leff * m.cox) if m.kf else 0.0
    return op


def flicker_psd(m: MosModel, w: float, l: float, f: float, gm: float) -> float:
    """栅参考闪烁噪声 S_vg = KF/(W L Cox) · f^(−AF)，V²/Hz。"""
    return m.kf / (w * l * m.cox) * abs(f) ** (-m.af) if m.kf else 0.0
