# MOS 器件参数（引擎实现的方程与工艺卡）

引擎用的是 **Shichman–Hodges 一级模型的连续实现**（外加几个可选项），不是 BSIM。本页写清楚它算了什么、没算什么，读器件表时才不会把模型误差当成设计问题。

## 一、坐标约定

- 全部按“有效源”坐标取**幅值**：NMOS `vgs = vg − vs`，`vds = vd − vs`，`vsb = vs − vb`；PMOS 四个端子先全部取负，按 NMOS 算，电流再取负号回到真实方向。所以器件表里 PMOS 的 Vgs、Vds、Id 都是正数（`id_signed` 才带方向）。
- `vds < 0` 时源漏互换（一级模型器件对称）。
- 端子电导直接给出 i_d 对 (vg, vd, vs, vb) 的四个偏导，四者之和为 0——**直流牛顿和小信号矩阵用的是同一组数**（Jacobian = 小信号 stamp）。

## 二、电流（`_core`）

```
a = vgs − vth                      过驱动 Vov
a ≤ 0（截止）：            id = 0
vds ≥ a（饱和）：          id = ½·k'·(W/L)·a²·(1 + λ·vds) / (1 + θ·a)
0 ≤ vds < a（线性）：      id = k'·(W/L)·(a·vds − ½vds²)·(1 + λ·vds) / (1 + θ·a)
```
三个区域在边界处电流与一阶导都连续，所以牛顿法收敛、小信号量不跳变。

| 选项 | 工艺卡字段 | 作用 |
|---|---|---|
| 体效应 | `gamma` `phi` | Vth = Vth0 + γ(√(φ + Vsb) − √φ)；Vsb 正偏超过 0.5φ 时按同斜率线性外推 |
| 沟道长度调制 | `lam`、`lam_l` | λ(L) = λ + λ_L/(L − 2LD)；校准卡按 L 逐点给出 λ，所以 `lam_l = 0` |
| 迁移率退化 | `theta` | Id 再除以 (1 + θ·Vov)，逼近速度饱和 |
| 热噪声系数 | `nfac` | γ（长沟道 2/3；校准卡按 L 拟合，NMOS 0.82、PMOS 0.37–0.82） |
| 按 L 的表 | `geo` | 由 `cmos_calibrate` 生成：每行 {l, vth0, kp, lam, theta, cgso, cgdo, cgbo, nfac, kf}，引擎按 log L 插值（`MosModel.at(l)`）|

总宽 W_total = W·nf·m（W 是单指宽度，nf 指数，m 并联个数）；有效长度 L_eff = L − 2LD。

## 三、小信号参数

| 量 | 饱和区 | 线性区 | 工具字段 |
|---|---|---|---|
| gm | 2Id/Vov（除以 1 + θVov 的修正）| k'·W/L·Vds / (…) | `gm` |
| gds | ≈ λId | k'·W/L·(Vov − Vds) + … | `gds` |
| gmb | η·gm，η = γ/(2√(φ + Vsb)) | 同左 | `gmb` |
| ro | 1/gds | 1/gds | `ro` |
| 本征增益 | gm·ro | — | `gain` |
| fT | gm/(2π·Cgs) | — | `ft_hz` |
| Vdsat | Vov | — | `vdsat` |
| 饱和余量 | Vds − Vov | 负 | `sat_margin_mv` |

## 四、电容（Meyer + 交叠 + 结）

```
本征（Meyer，a = Vov，b = Vov − Vds，Qg = ⅔CoxWL·(a² + ab + b²)/(a + b)）：
    Cgs = ⅔·CoxWL·a·(a + 2b)/(a + b)²      Cgd = ⅔·CoxWL·b·(2a + b)/(a + b)²
    饱和 (b = 0)：Cgs = ⅔CoxWL，Cgd = 0        Vds = 0 (b = a)：Cgs = Cgd = ½CoxWL
    截止附近用 s = 1/(1 + e^(−Vov/30mV)) 平滑过渡，Cgb = (1 − s)·CoxWL
交叠：     Cgs += cgso·W_total     Cgd += cgdo·W_total     Cgb += cgbo·W_total
结：       Cdb = cj·AD·(1 − vj/PB)^(−mj) + cjsw·PD·(1 − vj/PB)^(−mjsw)，vj = VB − VD（正偏为正）
           反偏越深电容越小；vj 超过 0.5·PB 截住。AD/PD 没给时按工艺卡的 ad_w·W_total
```
注意 Spectre 的 `mos1` 用的是 Meyer 的另一种分段（饱和 Cgs = 0.4CoxWL、Cgd = 0.267CoxWL），所以 level1 对照时引擎把工作点上的电容作为固定电容交给 Spectre，而不是让 mos1 自己算。

## 五、噪声（在工作点上）

```
沟道热噪声  S_id = 4kT·[ nfac·(gm + gmb) + gds·(1 − (1 − nfac)·sat) ]   A²/Hz
            sat = clip(vds/Vov, 0, 1)：饱和区 → nfac·(gm + gmb) + nfac·gds；线性区 → nfac·(gm + gmb) + gds
闪烁噪声    S_id = kf·gm²/(W_total·L_eff·cox)·(1/f)^af                  等价于 S_vg = kf/(W·L·Cox)·1/f
电阻        S_v = 4kT/R
```
`nfac` 是热噪声系数 γ。校准卡的 `kf` 是按 PDK 的闪烁噪声块拟合的等效值，不等于 PDK 的 KF。

## 六、工艺卡

| 名字 | 来源 | 用途 |
|---|---|---|
| `textbook18` | 教科书量级（Vth0 0.5 V，kp 100/50 µA/V²，λ 0.13 /V，Cox 4.18e-3，只有交叠电容）| 手算对照、教学 |
| `textbook05` | 0.5 µm 教科书参数（含结电容）| 手算对照 |
| `smic018_typ` | SMIC 0.18 µm 的量级估计（未校准）| 没跑校准前的占位 |
| `smic018_tt` | **由 PDK（n18/p18，tt）单管数据校准**（`cmos_calibrate`，2026-12-26）| 正式设计 |

`smic018_tt` 的要点（详见卡里的 `notes`）：
- 按 L = 0.18 … 2 µm 十个点逐点提取，引擎按 log L 插值。NMOS：Vth0 0.455 → 0.406 V，kp 330 → 225 µA/V²，θ 0.95 → ~0，λ 0.153 → 0.020；PMOS：Vth0 0.448 → 0.407 V，kp 76 → 47 µA/V²，θ 0.43 → 0.07，λ 0.214 → 0.028。
- 体效应 γn 0.58 / 2φF 1.07，γp 0.66 / 2φF 1.04；Cox_eff 8.62e-3 F/m²；结电容 cj 1.81e-3（mj 0.46）/ 2.04e-3（mj 0.44），侧壁并进了 cj；默认结面积按 PDK `n18_ckt` 的几何（ad = as = 0.54 µm·W，pd = ps ≈ 2.1·W）。
- 拟合残差：Id–Vg（Vov 0.1–0.6 V）最大 24%（NMOS）/ 13%（PMOS）；gm −7…−9%（NMOS）/ −5%（PMOS）；gds −10…−23%。**弱反型（Vov < 0.1 V）和线性区深处误差明显变大**。
- 提取条件：W = 10 µm、nf = 1，**未含窄宽效应和源漏电阻**——窄管、短 L 的真实电流会比引擎低。

模型名 `n18` / `p18` 在 SMIC 卡里自动映射为 NMOS / PMOS，所以 PDK 风格的网表可以直接读。

## 七、网表里覆盖模型参数

```spice
.model NMOS NMOS VTO=0.45 KP=180u LAMBDA=0.06 GAMMA=0.5 PHI=0.7 TOX=4.2n
```
支持 VTO KP LAMBDA GAMMA PHI TOX LD THETA CGSO CGDO CGBO CJ MJ CJSW MJSW PB KF AF（覆盖该类型的卡）。

## 八、没建模的效应（看结果时记住）

弱反型/亚阈值导电、DIBL、窄宽效应、源漏串联电阻、迁移率随纵向场的下降（只有 θ 一项）、速度饱和的完整形式、栅感应漏极泄漏、击穿、温漂（只有趋势缩放）、失配（没有蒙特卡洛）。
这些由 `cmos_spectre`（PDK 的 BSIM4）兜底：**趋势与调参方向用引擎，绝对值用 Spectre 复核**。
