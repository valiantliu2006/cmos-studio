"""频域分析：传递函数、极点、零点、端口阻抗、返回比（环路增益）、噪声、差分方程阶跃响应。

全部建立在同一个线性系统 (G + sC)·x = b(s) 上，不针对任何拓扑。右端项 b(s) = b0 + s·b1：
b1 来自被电压源驱动的固定节点经电容耦合进来的部分（输入的导数前馈）。

极点与状态空间
    把未知量分成“有电容的”D 和“纯代数的”A 两块，消去 A 块得
        ẋ_D = A·x_D + B0·u + B1·u̇，y = Cm·x_D + D·u
    极点就是 A 的特征值，不会混入广义特征值里的无穷大。
零点
    det[[G + sC, −b0 − s·b1],[−cᵀ, −d0]] = −det(G + sC)·H(s)，所以零点是这个矩阵束的广义特征值取负。
噪声
    伴随法：解一次转置方程 (G + sC)ᵀ·y = c_out，就得到每个噪声源到输出的转移阻抗。
阶跃响应
    没有导数前馈（B1 = 0）时，对 ẋ = Ax + B0u 做精确的零阶保持离散化，得到差分方程
        x[k+1] = A_d·x[k] + B_d·u[k]，A_d = e^{AΔt}，B_d = A⁻¹(A_d − I)B0，
    逐步递推。有导数前馈时直接对 (G + sC)x = b(s) 用梯形法（第一步后向欧拉）递推。
"""
from __future__ import annotations

import math
from collections import namedtuple

import numpy as np
from scipy import linalg as sla
from scipy import signal

from .process import KB
from .units import db

TWO_PI = 2.0 * math.pi
StateSpace = namedtuple("StateSpace", "A B Cm D B1 dyn alg")


def logspace(f1: float, f2: float, n: int = 60) -> np.ndarray:
    return np.logspace(math.log10(f1), math.log10(f2), n)


def _j(f) -> complex:
    return 1j * TWO_PI * f


def _source_pair(L, src: str, ac: float = 1.0):
    """右端项 (b0, b1)：b(s) = b0 + s·b1，都是实向量。"""
    b0 = L.source_vector(src, ac, s=0j).real
    b1 = np.imag(L.source_vector(src, ac, s=1.0j) - b0)      # b(1j) − b0 = 1j·b1
    return b0, b1


# ---------------------------------------------------------------------- 传递函数
def transfer(L, freqs, sources, outs, ac=None):
    """H[i, j, k]：第 i 个频点、第 j 个源（单位激励）、第 k 个输出 [(节点, 系数), …] 的响应。
    所有源拼成右端矩阵，每个频点只解一次线性方程。"""
    sources, outs = list(sources), list(outs)
    ac = list(ac) if ac is not None else [1.0] * len(sources)
    ns, no = len(sources), len(outs)
    H = np.zeros((len(freqs), ns, no), dtype=complex)
    if ns == 0 or no == 0:
        return H
    pairs = [_source_pair(L, src, a) for src, a in zip(sources, ac)]
    B0 = np.stack([p[0] for p in pairs], axis=1)                   # N × ns
    B1 = np.stack([p[1] for p in pairs], axis=1)
    C = np.array([L.out_vector(o) for o in outs])                 # no × N
    D = np.array([[L.out_direct(o, src) * a for src, a in zip(sources, ac)] for o in outs])   # no × ns
    if len(freqs) == 0:
        return H
    # 所有频点堆成一个三维数组一次求解（矩阵很小时，Python 循环调用的开销远大于计算本身）
    s_ = _j(np.asarray(freqs, dtype=float))
    A = L.G[None, :, :] + s_[:, None, None] * L.C[None, :, :]
    B = B0[None, :, :] + s_[:, None, None] * B1[None, :, :]
    try:
        X = np.linalg.solve(A, B)                                  # nf × N × ns
    except np.linalg.LinAlgError:                                  # 个别频点奇异：逐点回退到最小二乘
        X = np.array([L.solve(si, Bi) for si, Bi in zip(s_, B)])
    H[:] = np.einsum("kn,fnj->fjk", C, X) + D.T[None, :, :]
    return H


def at_dc(L, sources, outs):
    """s = 0 的响应 [输出, 源]。系统在原点有极点（积分器）时结果不可信。"""
    return transfer(L, [0.0], sources, outs)[0].T


# ---------------------------------------------------------------------- 状态空间
def partition(L):
    """动态未知量下标（C 矩阵里非零的行）与其余下标。C 对称，所以行、列是同一组。"""
    dyn = np.where(np.abs(L.C).sum(axis=1) > 0)[0]
    alg = np.setdiff1d(np.arange(L.N), dyn)
    return dyn, alg


def _reduce(L, B0, B1, Cfull):
    """消去代数块。B0、B1: N×k；Cfull: m×N。"""
    dyn, alg = partition(L)
    if len(alg):
        rhs = np.column_stack([L.G[np.ix_(alg, dyn)], B0[alg], B1[alg]])
        X = np.linalg.solve(L.G[np.ix_(alg, alg)], rhs)
        K, Kb0, Kb1 = X[:, : len(dyn)], X[:, len(dyn):len(dyn) + B0.shape[1]], X[:, len(dyn) + B0.shape[1]:]
        Gred = L.G[np.ix_(dyn, dyn)] - L.G[np.ix_(dyn, alg)] @ K
        B0r = B0[dyn] - L.G[np.ix_(dyn, alg)] @ Kb0
        B1r = B1[dyn] - L.G[np.ix_(dyn, alg)] @ Kb1
        Cm = Cfull[:, dyn] - Cfull[:, alg] @ K
        D = Cfull[:, alg] @ Kb0
    else:
        Gred, B0r, B1r, Cm, D = L.G, B0, B1, Cfull, np.zeros((Cfull.shape[0], B0.shape[1]))
    Cdd = L.C[np.ix_(dyn, dyn)]
    try:
        Ci = np.linalg.inv(Cdd)
    except np.linalg.LinAlgError:
        Ci = np.linalg.pinv(Cdd)
    return np.real(-Ci @ Gred), np.real(Ci @ B0r), np.real(Ci @ B1r), np.real(Cm), np.real(D), (dyn, alg)


def state_space(L, sources, outs, ac=None) -> StateSpace:
    """ẋ = A x + B u + B1 u̇，y = Cm x + D u。输入是各独立源的单位激励，输出是各 [(节点, 系数), …]。"""
    ac = ac or [1.0] * len(sources)
    pairs = [_source_pair(L, s, a) for s, a in zip(sources, ac)]
    B0 = np.column_stack([p[0] for p in pairs])
    B1 = np.column_stack([p[1] for p in pairs])
    Cfull = np.array([L.out_vector(o) for o in outs])
    Ddir = np.array([[L.out_direct(out, src) * a for src, a in zip(sources, ac)] for out in outs])
    A, B0r, B1r, Cm, D, info = _reduce(L, B0, B1, Cfull)
    # 导数前馈吸收进状态：令 z = x − B1·u，则 ż = A z + (B0 + A·B1)u，y = Cm·z + (Cm·B1 + D)·u
    D = D + Ddir
    B = B0r + A @ B1r
    D = Cm @ B1r + D
    return StateSpace(A, B, Cm, D, B1r, *info)


def poles(L) -> np.ndarray:
    """全部有限极点 s（rad/s），按 |s| 从小到大。"""
    dyn, alg = partition(L)
    if len(dyn) == 0:
        return np.zeros(0, dtype=complex)
    Gred = L.G[np.ix_(dyn, dyn)].copy()
    if len(alg):
        Gred -= L.G[np.ix_(dyn, alg)] @ np.linalg.solve(L.G[np.ix_(alg, alg)], L.G[np.ix_(alg, dyn)])
    Cdd = L.C[np.ix_(dyn, dyn)]
    try:
        A = -np.linalg.solve(Cdd, Gred)
    except np.linalg.LinAlgError:
        A = -np.linalg.pinv(Cdd) @ Gred
    ev = np.linalg.eigvals(A)
    return ev[np.argsort(np.abs(ev))]


def zeros(L, source: str, out, ac: float = 1.0) -> np.ndarray:
    """从某个源到某个输出的传输零点 s（rad/s），按 |s| 从小到大。
    H(s) = Cm(sI − A)⁻¹B + D 的有限零点 = 矩阵束 ([[A, B],[Cm, D]], diag(I, 0)) 的广义特征值。"""
    ss = state_space(L, [source], [out], [ac])
    n = ss.A.shape[0]
    if n == 0:
        return np.zeros(0, dtype=complex)
    M = np.block([[ss.A, ss.B], [ss.Cm, ss.D]])
    Z = np.zeros_like(M)
    Z[:n, :n] = np.eye(n)
    alpha, beta = sla.eig(M, Z, right=False, homogeneous_eigvals=True)
    with np.errstate(divide="ignore", invalid="ignore"):
        z = alpha / beta
    ok = np.isfinite(z) & (np.abs(beta) > 1e-12 * np.abs(beta).max())
    z = z[ok]
    p = poles(L)
    bound = 1e3 * max(float(np.abs(p).max()) if p.size else 1.0, 1.0)
    z = z[np.abs(z) < bound]
    return z[np.argsort(np.abs(z))]


# ---------------------------------------------------------------------- 端口阻抗
def port_impedance(L, nodes, freqs) -> np.ndarray:
    """独立源置零后，在端口注入 1 A 的阻抗 Z(f)。端口上的电压源必须已按 open_sources 处理。"""
    b = L.inject(nodes)
    out = [(nodes[0], 1.0)] if len(nodes) < 2 else [(nodes[0], 1.0), (nodes[1], -1.0)]
    c = L.out_vector(out)
    return np.array([np.dot(c, L.solve(_j(f), b)) for f in freqs])


# ---------------------------------------------------------------------- 返回比
def return_ratio(L, d: str, s: str, g: str, gm: float, freqs) -> np.ndarray:
    """返回比 T(s)。L 必须已用 gm_override={器件名: 0} 装配（受控源断开）。

    在断口处注入 1 A 的测试电流（方向与原受控源 i_ds 相同：流入漏极 d、流出源极 s），
    读回归来的控制电压 v_ctrl = v(g) − v(s)，T = −gm·v_ctrl / i_t。负反馈时 T 在低频为正实数。
    """
    b = np.zeros(L.N, dtype=complex)
    rd, rs = L.idx(d), L.idx(s)
    if rd is not None:
        b[rd] -= 1.0
    if rs is not None:
        b[rs] += 1.0
    c = L.out_vector([(g, 1.0), (s, -1.0)])
    T = np.zeros(len(freqs), dtype=complex)
    for i, f in enumerate(freqs):
        T[i] = -gm * np.dot(c, L.solve(_j(f), b))
    return T


# ---------------------------------------------------------------------- 噪声
def noise_psd(L, freqs, out, sources_psd):
    """输出端噪声电压功率谱 V²/Hz。sources_psd: [(节点a, 节点b, S_th, S_fl@1Hz, af)]。"""
    c = L.out_vector(out)
    S = np.zeros(len(freqs))
    for i, f in enumerate(freqs):
        y = np.linalg.solve((L.G + _j(f) * L.C).T, c)   # 伴随方程（普通转置，不是共轭转置）
        for a, b, s_th, s_fl, af in sources_psd:
            ia, ib = L.idx(a), L.idx(b)
            z = (0.0 if ia is None else -y[ia]) + (0.0 if ib is None else y[ib])
            S[i] += abs(z) ** 2 * (s_th + (s_fl * f ** (-af) if s_fl else 0.0))
    return S


def integrate_noise(freqs: np.ndarray, S: np.ndarray) -> float:
    """频率轴上梯形积分，返回 RMS 噪声（V）。"""
    return math.sqrt(float(np.trapezoid(np.maximum(S, 0.0), freqs)))


def resistor_psd(R: float, temp_c: float = 27.0) -> float:
    return 4.0 * KB * (273.15 + temp_c) / R


# ---------------------------------------------------------------------- 差分方程阶跃
def discretize(A, B, dt: float):
    """精确零阶保持离散化：x[k+1] = Ad·x[k] + Bd·u[k]。
    Ad = e^{AΔt}，Bd = A⁻¹(Ad − I)B。用增广矩阵 [[A, B],[0, 0]] 的指数一次算出，A 奇异也成立。"""
    n, k = A.shape[0], B.shape[1]
    E = np.zeros((n + k, n + k))
    E[:n, :n] = A * dt
    E[:n, n:] = B * dt
    Ed = sla.expm(E)
    return Ed[:n, :n], Ed[:n, n:]


def simulate(A, B, Cm, D, u, dt: float):
    """按差分方程递推：x[k+1] = Ad·x[k] + Bd·u[k]，y[k] = Cm·x[k] + D·u[k]。初始状态为 0。"""
    Ad, Bd = discretize(A, B, dt)
    x = np.zeros(A.shape[0])
    Y = np.zeros((len(u), Cm.shape[0]))
    for k, uk in enumerate(u):
        uk = np.asarray(uk, dtype=float).reshape(-1)
        Y[k] = Cm @ x + D @ uk
        x = Ad @ x + Bd @ uk
    return Y


def simulate_mna(L, sources, outs, u, dt: float, ac=None):
    """对 (G + sC)·x = b(s) 直接用梯形法递推（第一步用后向欧拉压住未解析的高频模态）。
    u[k] 是第 k 步各输入的幅率。返回 y[k]（各输出）。"""
    ac = ac or [1.0] * len(sources)
    pairs = [_source_pair(L, s, a) for s, a in zip(sources, ac)]
    b0 = np.column_stack([p[0] for p in pairs]).sum(axis=1)
    b1 = np.column_stack([p[1] for p in pairs]).sum(axis=1)
    u = np.asarray(u, dtype=float).reshape(len(u), -1) @ np.array(ac)[:, None]
    u = u[:, 0]
    G, C = L.G, L.C
    x = np.zeros(L.N)
    Y = np.zeros((len(u), len(outs)), dtype=complex)
    A1 = G + C / dt                                      # 后向欧拉
    A2 = G + 2.0 * C / dt                                # 梯形
    lu1 = sla.lu_factor(A1)
    lu2 = sla.lu_factor(A2)
    uprev = 0.0
    for k in range(len(u)):
        if k == 0:
            rhs = b0 * u[k] + b1 * (u[k] - 0.0) / dt
            x = sla.lu_solve(lu1, rhs)
        else:                                               # C(xₖ₊₁−xₖ)/Δt = −G(xₖ₊₁+xₖ)/2 + b0·ū + b1·Δu/Δt
            rhs = (2.0 * C / dt - G) @ x + b0 * (u[k] + uprev) + b1 * (u[k] - uprev) * (2.0 / dt)
            x = sla.lu_solve(lu2, rhs)
        uprev = u[k]
        for m, out in enumerate(outs):
            Y[k, m] = L.out_value(x, out)
    return Y.real if np.all(Y.imag == 0) else Y


def step_response(L, sources, outs, t_total: float, n: int = 3000):
    """单位阶跃响应（线性、零初态），用精确离散化的差分方程递推。返回 (t, y[n, 输出])。"""
    dt = t_total / n
    t = np.arange(n) * dt
    ss = state_space(L, sources, outs)
    return t, simulate(ss.A, ss.B, ss.Cm, ss.D, np.ones(n), dt)


def step_metrics(t: np.ndarray, y: np.ndarray) -> dict:
    """阶跃响应指标：终值、10–90% 上升时间、过冲、2% 建立时间、振铃频率。"""
    y = np.asarray(y, dtype=float)
    final = float(y[-1])
    out = {"final": final}
    amp = final - y[0]
    if abs(amp) < 1e-18:
        return out
    yn = (y - y[0]) / amp                                   # 归一化到 0 → 1

    def first_cross(level):
        idx = np.where((yn[:-1] < level) & (yn[1:] >= level))[0]
        return None if len(idx) == 0 else int(idx[0])

    i10, i90 = first_cross(0.1), first_cross(0.9)
    out["rise_time"] = float(t[i90] - t[i10]) if i10 is not None and i90 is not None else None
    peak = float(yn.max()) if amp > 0 else float(yn.min())
    out["overshoot_pct"] = float(max(0.0, (peak - 1.0) * 100.0))
    outside = np.where(np.abs(yn - 1.0) > 0.02)[0]
    out["settle_time_2pct"] = float(t[outside[-1] + 1]) if outside.size and outside[-1] + 1 < len(t) else (
        0.0 if not outside.size else None)
    peaks, _ = signal.find_peaks(yn if amp > 0 else -yn, prominence=0.002)
    out["ring_freq_hz"] = float(1.0 / np.diff(t[peaks]).mean()) if len(peaks) >= 2 else None
    return out


def phase_margin(freqs: np.ndarray, T: np.ndarray, ref_phase: float | None = None) -> dict:
    """由环路增益 T(f) 求穿越频率、相位裕度、增益裕度。相位以低频相位为参考（负反馈在低频为 0°）。"""
    mag = np.abs(T)
    rel = np.degrees(np.unwrap(np.angle(T)))
    ref = rel[0] if ref_phase is None else ref_phase
    rel = rel - ref
    lf = np.log10(freqs)
    out = {"pm_deg": None, "gm_db": None, "f_ug": None, "f_180": None, "t_dc": complex(T[0]), "t_dc_db": db(mag[0])}
    lm = np.log10(np.maximum(mag, 1e-300))
    for i in range(len(freqs) - 1):                         # |T| = 1 穿越点
        if lm[i] >= 0 >= lm[i + 1] and lm[i + 1] != lm[i]:
            w = lm[i] / (lm[i] - lm[i + 1])
            out["f_ug"] = 10 ** (lf[i] + w * (lf[i + 1] - lf[i]))
            out["pm_deg"] = 180.0 + rel[i] + w * (rel[i + 1] - rel[i])
            break
    for i in range(len(freqs) - 1):                         # 相位 −180° 处
        if rel[i] >= -180 >= rel[i + 1] and rel[i + 1] != rel[i]:
            w = (rel[i] + 180) / (rel[i] - rel[i + 1])
            out["f_180"] = 10 ** (lf[i] + w * (lf[i + 1] - lf[i]))
            out["gm_db"] = -20.0 * lm[i] + 20.0 * w * (lm[i] - lm[i + 1])
            break
    return out
