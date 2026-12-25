"""工艺卡：一级模型（Shichman–Hodges）参数，外加两个默认关闭的可选项。

* ``lam_l``：沟道长度调制随 L 变化，λ(L) = lam + lam_l / (L − 2·ld)。为 0 时 λ 是常数（课本写法）。
* ``theta``：迁移率退化，Id 再除以 (1 + θ·Vov)。为 0 时就是纯一级模型。
* ``geo``：按沟道长度逐点提取的参数表（:mod:`cmoslab.calibrate` 生成，每行 {l, vth0, kp, lam, theta, cgso, cgdo, cgbo, nfac, kf}），
  引擎取模型时按 log L 插值（:meth:`MosModel.at`），用来贴近真实工艺里随 L 变的阈值滚落、速度饱和等。

所有电压、电流都存“幅值”：PMOS 的 vth0 是 |Vthp|，kp 是 µpCox。
"""
from __future__ import annotations

import copy
import math
import json
import os
from dataclasses import asdict, dataclass, field, fields

EPS_OX = 3.45e-11          # F/m，3.9 ε0
KB = 1.380649e-23          # J/K
Q_E = 1.602176634e-19      # C
T0_C = 27.0


def np_interp(x: float, xs: list, ys: list) -> float:
    """一维线性插值（两端夹住），不依赖 numpy。"""
    if x <= xs[0]:
        return ys[0]
    for i in range(len(xs) - 1):
        if x <= xs[i + 1]:
            w = (x - xs[i]) / (xs[i + 1] - xs[i]) if xs[i + 1] > xs[i] else 0.0
            return ys[i] + w * (ys[i + 1] - ys[i])
    return ys[-1]


def vth_temp_scale(temp_c: float = T0_C) -> float:
    """热电压相对 27 °C 的比例；kT/q 在 27 °C 为 25.86 mV。"""
    return (273.15 + temp_c) / 300.30


@dataclass
class MosModel:
    vth0: float = 0.45      # V，零偏阈值电压幅值
    kp: float = 150e-6      # A/V²，µCox
    gamma: float = 0.4      # √V，体效应系数
    phi: float = 0.8        # V，2φF
    lam: float = 0.06       # 1/V，沟道长度调制
    cox: float = 4.0e-3     # F/m²
    ld: float = 0.0         # m，横向扩散
    lam_l: float = 0.0      # m/V；非零时 λ(L) = lam + lam_l/(L − 2 ld)
    theta: float = 0.0      # 1/V；非零时 Id/(1 + θ Vov)
    cgso: float = 0.0       # F/m，栅源交叠
    cgdo: float = 0.0       # F/m，栅漏交叠
    cgbo: float = 0.0       # F/m，栅体交叠
    cj: float = 0.0         # F/m²，结电容（零偏）
    mj: float = 0.5
    pb: float = 0.8         # V，结内建电势
    cjsw: float = 0.0       # F/m，侧壁结电容
    mjsw: float = 0.33
    ad_w: float = 0.0       # 未给 ad 时的默认漏面积 / 栅宽（m）
    as_w: float = 0.0       # 未给 as 时的默认源面积 / 栅宽（m）
    pd_w: float = 0.0       # 未给 pd 时的默认漏周长 / 栅宽
    ps_w: float = 0.0
    kf: float = 0.0         # V²·F；闪烁噪声 S_vg = kf/(W L Cox) · f^(−af)
    af: float = 1.0
    nfac: float = 2.0 / 3.0  # 热噪声系数 γ（长沟道 2/3）
    geo: list = field(default_factory=list)   # 按沟道长度逐点提取的参数表；空表 = 参数与 L 无关

    _GEO_LOG = ("kp", "lam", "theta", "cgso", "cgdo", "cgbo", "kf", "cj", "cjsw")

    def at(self, l: float) -> "MosModel":
        """按沟道长度取模型：``geo`` 表按 log L 插值（两端取最近的点），没有表就返回自身。"""
        if not self.geo:
            return self
        rows = sorted((r for r in self.geo if r.get("l")), key=lambda r: r["l"])
        if not rows:
            return self
        x = math.log(max(l, 1e-9))
        xs = [math.log(r["l"]) for r in rows]
        new = copy.copy(self)
        new.geo, new.lam_l = [], 0.0
        for k in set(rows[0]) - {"l"}:
            if not hasattr(new, k):
                continue
            logy = k in self._GEO_LOG
            ys = [math.log(max(float(r[k]), 1e-300)) if logy else float(r[k]) for r in rows]
            v = float(np_interp(x, xs, ys))
            setattr(new, k, math.exp(v) if logy else v)
        return new

    def lambda_at(self, l: float) -> float:
        if self.lam_l:
            return self.lam + self.lam_l / max(l - 2.0 * self.ld, 0.05e-6)
        return self.lam

    @property
    def tox(self) -> float:
        return EPS_OX / self.cox

    def scaled(self, temp_c: float) -> "MosModel":
        """温度只改迁移率（T^−1.5）和阈值（−2 mV/°C），供趋势分析。"""
        r = (273.15 + temp_c) / 300.30
        m = copy.copy(self)
        m.kp = self.kp * r ** -1.5
        m.vth0 = self.vth0 - 2e-3 * (temp_c - T0_C)
        return m


_TYPE_KEYS = {"n": ("nmos", "n", "nch", "n18", "n33"), "p": ("pmos", "p", "pch", "p18", "p33")}
_SPICE_ALIAS = {  # SPICE .model 名 → 本模块字段
    "vto": "vth0", "kp": "kp", "gamma": "gamma", "phi": "phi", "lambda": "lam", "tox": None,
    "ld": "ld", "laml": "lam_l", "theta": "theta", "cgso": "cgso", "cgdo": "cgdo", "cgbo": "cgbo",
    "cj": "cj", "mj": "mj", "pb": "pb", "cjsw": "cjsw", "mjsw": "mjsw", "kf": "kf", "af": "af",
    "nfac": "nfac", "adw": "ad_w", "asw": "as_w", "pdw": "pd_w", "psw": "ps_w",
}


@dataclass
class Process:
    name: str = "textbook05"
    title: str = "教科书通用工艺"
    vdd: float = 1.8
    lmin: float = 0.18e-6
    temp_c: float = T0_C
    n: MosModel = field(default_factory=MosModel)
    p: MosModel = field(default_factory=MosModel)
    aliases: dict[str, str] = field(default_factory=dict)   # 网表模型名 → "nmos"/"pmos"
    source: str = "built-in"
    tech: str = ""            # Cadence 工艺名，如 smic018
    notes: list[str] = field(default_factory=list)

    # ---------- 基本 ----------
    def model(self, type_: str) -> MosModel:
        return self.p if type_ == "pmos" else self.n

    def mos_type(self, token: str) -> str | None:
        """由模型名判断 nmos / pmos；判断不了返回 None。"""
        t = token.strip().lower()
        if t in self.aliases:
            return self.aliases[t]
        if t.startswith("pmos") or t.startswith("pch"):
            return "pmos"
        if t.startswith("nmos") or t.startswith("nch"):
            return "nmos"
        if len(t) <= 4 and t[0] in "pn" and (t[1:].isdigit() or len(t) == 1):
            return "pmos" if t[0] == "p" else "nmos"
        return None

    def vt(self, temp_c: float | None = None) -> float:
        return KB * (273.15 + (self.temp_c if temp_c is None else temp_c)) / Q_E

    # ---------- SPICE .model 覆盖 ----------
    def with_model(self, model_name: str, params: dict[str, float]) -> "Process":
        """按 SPICE ``.model`` 改一张新卡（只支持 NMOS / PMOS 两类模型）。"""
        t = model_name.lower()
        if "pmos" in t or t.startswith("p"):
            type_ = "pmos"
        elif "nmos" in t or t.startswith("n"):
            type_ = "nmos"
        else:
            raise ValueError(f"无法从模型名 {model_name!r} 判断 NMOS/PMOS")
        old = self.model(type_)
        new = copy.copy(old)
        for k, v in params.items():
            key = k.lower()
            if key in ("level", "nlevel", "type", "is", "n"):
                continue
            if key == "tox":
                new.cox = EPS_OX / v
            elif key in _SPICE_ALIAS and _SPICE_ALIAS[key]:
                setattr(new, _SPICE_ALIAS[key], abs(v) if key == "vto" else v)
            else:
                raise ValueError(f".model 里不认识的参数 {k!r}（一级模型只用到 VTO KP LAMBDA GAMMA PHI TOX LD CGSO CGDO CJ MJ CJSW MJSW PB KF AF）")
        out = copy.copy(self)
        out.aliases = dict(self.aliases)
        out.aliases[t] = type_
        if type_ == "pmos":
            out.p = new
        else:
            out.n = new
        return out

    # ---------- 序列化 ----------
    def to_dict(self) -> dict:
        d = asdict(self)
        return d

    @staticmethod
    def from_dict(d: dict) -> "Process":
        d = dict(d)
        d["n"] = MosModel(**d["n"])
        d["p"] = MosModel(**d["p"])
        known = {f.name for f in fields(Process)}
        return Process(**{k: v for k, v in d.items() if k in known})

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2, ensure_ascii=False)

    def summary(self) -> dict:
        def one(m: MosModel, tag: str) -> dict:
            return {
                "type": tag, "vth0": m.vth0, "kp": m.kp, "gamma": m.gamma, "phi": m.phi,
                "lam": m.lam, "lam_l": m.lam_l, "theta": m.theta, "cox": m.cox, "tox": m.tox,
                "cgso": m.cgso, "cgdo": m.cgdo, "cj": m.cj, "cjsw": m.cjsw, "pb": m.pb,
                "kf": m.kf, "af": m.af,
            }
        return {"name": self.name, "title": self.title, "vdd": self.vdd, "lmin": self.lmin,
                "temp_c": self.temp_c, "source": self.source, "tech": self.tech,
                "n": one(self.n, "nmos"), "p": one(self.p, "pmos"), "notes": list(self.notes)}


# ---------------------------------------------------------------- 内置工艺卡
def _smic018_typ() -> Process:
    """SMIC 0.18 µm 的“典型量级”卡：只用于趋势和占位，精确值见校准卡 smic018_tt。"""
    cox = EPS_OX / 4.2e-9
    n = MosModel(vth0=0.45, kp=2.7e-4, gamma=0.58, phi=0.80, lam=0.05, cox=cox, lam_l=0.03e-6, theta=0.3,
                 cgso=1.2e-10, cgdo=1.2e-10, cj=1.0e-3, mj=0.42, pb=0.9, cjsw=2.4e-10, mjsw=0.30,
                 ad_w=0.9e-6, as_w=0.9e-6, pd_w=2.8e-6, ps_w=2.8e-6, kf=2e-25, af=1.0, nfac=2.0 / 3.0)
    p = MosModel(vth0=0.48, kp=6.6e-5, gamma=0.50, phi=0.85, lam=0.08, cox=cox, lam_l=0.04e-6, theta=0.5,
                 cgso=1.2e-10, cgdo=1.2e-10, cj=1.1e-3, mj=0.45, pb=0.9, cjsw=2.6e-10, mjsw=0.30,
                 ad_w=0.9e-6, as_w=0.9e-6, pd_w=2.8e-6, ps_w=2.8e-6, kf=1e-25, af=1.0, nfac=2.0 / 3.0)
    return Process(name="smic018_typ", title="SMIC 0.18 µm（典型量级，未校准）", vdd=1.8, lmin=0.18e-6,
                   n=n, p=p, aliases={"n18": "nmos", "p18": "pmos", "nmos": "nmos", "pmos": "pmos"},
                   source="typical-order-of-magnitude", tech="smic018",
                   notes=["数值是量级估计；正式结果请用校准卡 smic018_tt 或 Spectre 复核。"])


def _textbook05() -> Process:
    cox = EPS_OX / 9.5e-9
    n = MosModel(vth0=0.45, kp=127e-6, gamma=0.40, phi=0.70, lam=0.06, cox=cox, ld=0.04e-6,
                 cgso=1.6e-10, cgdo=1.6e-10, cj=0.9e-3, mj=0.5, pb=0.8, cjsw=2.5e-10, mjsw=0.33,
                 ad_w=1.5e-6, as_w=1.5e-6, pd_w=4.5e-6, ps_w=4.5e-6, kf=5e-25, af=1.0, nfac=2.0 / 3.0)
    p = MosModel(vth0=0.47, kp=36e-6, gamma=0.45, phi=0.75, lam=0.08, cox=cox, ld=0.05e-6,
                 cgso=1.6e-10, cgdo=1.6e-10, cj=1.0e-3, mj=0.5, pb=0.8, cjsw=2.6e-10, mjsw=0.33,
                 ad_w=1.5e-6, as_w=1.5e-6, pd_w=4.5e-6, ps_w=4.5e-6, kf=3e-25, af=1.0, nfac=2.0 / 3.0)
    return Process(name="textbook05", title="教科书通用 0.5 µm 工艺", vdd=3.3, lmin=0.5e-6, n=n, p=p,
                   aliases={"nmos": "nmos", "pmos": "pmos"}, source="textbook-order-of-magnitude",
                   notes=["用于手算对照的通用参数；课程若给定 µnCox、Vth、λ，请用 .model 覆盖。"])


def _textbook18() -> Process:
    """与 Sonnet 仿真台同量级的 1.8 V 通用卡（λ 取 0.13 /V 的强调制情形）。"""
    cox = 4.18e-3
    n = MosModel(vth0=0.50, kp=100e-6, gamma=0.45, phi=0.75, lam=0.13, cox=cox,
                 cgso=0.3e-10, cgdo=0.3e-10, kf=5e-25, af=1.0, nfac=2.0 / 3.0)
    p = MosModel(vth0=0.50, kp=50e-6, gamma=0.45, phi=0.75, lam=0.13, cox=cox,
                 cgso=0.3e-10, cgdo=0.3e-10, kf=3e-25, af=1.0, nfac=2.0 / 3.0)
    return Process(name="textbook18", title="通用 1.8 V 教科书卡（无结电容）", vdd=1.8, lmin=0.18e-6, n=n, p=p,
                   aliases={"nmos": "nmos", "pmos": "pmos", "n18": "nmos", "p18": "pmos"},
                   source="textbook-order-of-magnitude",
                   notes=["只含交叠电容与本征电容，适合和手算逐项对照；贴近真实工艺请用 smic018_tt。"])


BUILTIN: dict[str, type[Process]] = {"textbook05": _textbook05, "textbook18": _textbook18, "smic018_typ": _smic018_typ}
PROCESS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "process")


def _json_paths() -> list[str]:
    env = os.environ.get("CMOSLAB_PROCESS_DIR")
    dirs = [PROCESS_DIR] + ([env] if env else [])
    out = []
    for d in dirs:
        if os.path.isdir(d):
            out += [os.path.join(d, f) for f in sorted(os.listdir(d)) if f.endswith(".json")]
    return out


def available() -> list[str]:
    names = [os.path.splitext(os.path.basename(p))[0] for p in _json_paths()]
    return names + [k for k in BUILTIN if k not in names]


def load(name: str | None = None) -> Process:
    """按名字加载工艺卡：先找 process/<name>.json，再找内置。``None`` 用 smic018_tt，没有则退回 smic018_typ。"""
    if name and os.path.isfile(name):
        with open(name, encoding="utf-8") as f:
            return Process.from_dict(json.load(f))
    key = (name or "smic018_tt").strip() or "smic018_tt"
    for p in _json_paths():
        if os.path.splitext(os.path.basename(p))[0] == key:
            with open(p, encoding="utf-8") as f:
                return Process.from_dict(json.load(f))
    if key in BUILTIN:
        return BUILTIN[key]()
    if name is None:
        return BUILTIN["smic018_typ"]()
    raise KeyError(f"没有工艺卡 {name!r}；可用：{', '.join(available())}")
