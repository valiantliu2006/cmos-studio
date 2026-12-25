# CMOS 参数与公式总结

约定：NMOS 为主，PMOS 全部取幅值；`k' = µCox`（工艺卡里的 `kp`）；`Vov = Vgs − Vth`（过驱动电压，SPICE 里叫 Vdsat）；β 在本文件里按器件意义写 `β_dev = k'·W/L`，反馈系数只写 `β_fb`。

## 一、参数速查（你点名的那些量）

| 参数 | 意义 | 关键公式 | 工具里叫 |
|---|---|---|---|
| W / L | 宽长比 | β_dev = k'·W/L；Id ∝ W/L | `devices[].w` `.l`，变量 `win` `lin` … |
| L | 沟道长度 | λ ≈ λ₀ + λ_L/(L − 2LD)：L↑ → ro↑、增益↑、闪烁噪声↓、速度↓ | `.l`、工艺卡 `lam` `lam_l` |
| Cox | 单位面积栅电容 | Cox = εox/tox，εox = 3.45e-11 F/m（SiO₂）；Cgg ≈ Cox·W·L | 工艺卡 `cox`（smic018 ≈ 8.6e-3 F/m²）|
| Cgs | 栅源电容 | 饱和 ⅔·Cox·WL + Cgso·W；线性区 ½·Cox·WL | `devices[].cgs` |
| Cgd | 栅漏电容 | 饱和 ≈ Cgdo·W（交叠，Miller 电容）；线性区 ½·Cox·WL | `.cgd` |
| Cds | 漏源电容 | 本征 ≈ 0；只有 Cdb + Csb（结电容） | `.cdb` `.csb` |
| gm | 跨导 | 饱和 2Id/Vov = √(2k'·W/L·Id) = 2k'·W/L·Vov；线性区 k'·W/L·Vds | `.gm` |
| gmb | 体跨导 | gmb = η·gm，η = γ/(2√(2φF + Vsb)) | `.gmb` |
| ro | 输出电阻（沟道长度调制）| 饱和 1/(λId)；本征增益 gm·ro = 2/(λVov) | `.ro` `.gds` `.gain` |
| Iss | 尾电流 / 偏置电流 | 决定 gm、功耗 Iss·VDD、压摆率 Iss/Cc | 变量 `iss`，`idd_ua` |
| VDD | 电源 | 功耗、摆幅上限、共模范围 | 工艺卡 `vdd` |
| Vgs Vgd Vds | 端子电压 | 饱和条件 Vds ≥ Vov（即 Vgd ≤ Vth）；Vdsat = Vov | `.vgs` `.vds` `.vov` `.vdsat` |
| Vth | 阈值 | Vth = Vth0 + γ(√(2φF + Vsb) − √2φF) | `.vth` |
| A（开环）| 开环增益 | 单级 A = −Gm·Rout；多级相乘；A(s) = A₀/(1 + s/p₁)… | `gain_db`、曲线 `bode` |
| β（环路增益）| 反馈系数 / 回路增益 | T = β_fb·A；闭环 Af = A/(1 + T) | 网表 `.beta`，`t_dc_db` |
| A（闭环）| 闭环增益 | Af = A/(1 + β_fb·A)；单位增益反馈 β_fb = 1 | `cl_gain_db` |
| C | 电容（负载 / 补偿）| 极点 p = 1/(2πRC)；GBW = Gm/(2πCc)；SR = Iss/Cc | 变量 `cc` `cl` |
| Rin | 输入电阻 | MOS 栅极 ∞（只有 Cin）；闭环串联反馈 ×(1+T) | `rin_ohm` `cin_pf` |
| Rout | 输出电阻 | 共源 ro₁∥ro₂；共源共栅 ≈ gm·ro²；闭环并联反馈 /(1+T) | `rout_ohm` |
| R·C | 节点时间常数 | 每个节点：R = 该节点所有到交流地的电阻并联，C = 所有电容之和 | 拓扑识别的 `node_rc` |
| p₁ p₂ | 第一、第二极点 | p₁ = 1/(R₁C₁)（主极点，Miller 后 C₁ 含 Cc(1 + gm₂R₂)）；p₂ = gm₂/C_L | `p1_hz` `p2_hz` |
| 零点 z | 米勒零点 | z = gm₂/Cc（右半平面）；串 Rz：z = 1/[Cc(1/gm₂ − Rz)] | `z1_hz` `z1_rhp` |
| GBW | 单位增益带宽 | gm₁/(2πCc) | `gbw_hz` |
| PM / GM | 相位裕度 / 增益裕度 | PM = 180° + ∠T(f_ug)；GM = −20log\|T(f₁₈₀)\| | `pm_deg` `gm_db` |
| 噪声 | 热噪声、闪烁噪声 | S_id,th = 4kT·γ·gm（γ = 2/3）；S_vg,1/f = KF/(WLCox)·1/f | `en_1k_nv` `noise_rms_uv` |
| swing | 输出摆幅 | 每侧 = VDD − ΣVov(堆叠管) − 余量 | `swing_v` `vout_lo_v` `vout_hi_v` |

## 二、直流（大信号）

```
截止   Vov ≤ 0：                      Id = 0
线性   0 < Vds < Vov：                Id = k'·(W/L)·(Vov·Vds − Vds²/2)·(1 + λVds)
饱和   Vds ≥ Vov：                    Id = ½·k'·(W/L)·Vov²·(1 + λVds)
迁移率退化（引擎可选项）：             以上再除以 (1 + θ·Vov)
体效应：                              Vth = Vth0 + γ(√(2φF + Vsb) − √2φF)，Vsb ≥ 0
沟道长度调制：                        λ = λ₀ + λ_L/(L − 2LD)
温度（趋势）：                        µ ∝ T^−1.5，Vth ≈ −2 mV/°C
```
边界连续：线性区与饱和区在 Vds = Vov 处电流和导数都相等（引擎的 `_core` 就是这么写的，牛顿法靠它收敛）。

## 三、小信号（在工作点上）

| 量 | 饱和区 | 线性区 |
|---|---|---|
| gm | 2Id/Vov | k'·W/L·Vds |
| gds | λ·½k'·W/L·Vov² = λId/(1 + λVds) ≈ λId | k'·W/L·(Vov − Vds) + λ·（线性区电流项）|
| gmb | η·gm，η = γ/(2√(2φF + Vsb)) | 同左 |
| ro | 1/gds | 1/gds |
| 本征增益 | gm·ro = 2/(λVov) | gm/gds = Vds/(Vov − Vds)（远小于 1）|
| fT | gm/(2π·Cgs) ≈ 1.5·µ·Vov/(2π·L²) | — |
| Cgs | ⅔·Cox·W·L + Cgso·W | ½·Cox·W·L + Cgso·W（Vds = 0 时）|
| Cgd | Cgdo·W | ½·Cox·W·L + Cgdo·W（Vds = 0 时）|
| Cgb | 0（强反型）| — |
| Cdb / Csb | Cj·AD·(1 − V_R/PB)^(−MJ) + Cjsw·PD·(1 − V_R/PB)^(−MJSW)，V_R 为反偏电压 | 同左 |

Meyer 模型（引擎用的）：a = Vov，b = Vov − Vds，
`Cgs = ⅔·CoxWL·a(a + 2b)/(a + b)²`，`Cgd = ⅔·CoxWL·b(2a + b)/(a + b)²`；饱和 b = 0 → (⅔, 0)；Vds = 0 → (½, ½)。

## 四、单级电路（长沟道近似，解释趋势用）

| 结构 | 增益 | 输出电阻 | 要点 |
|---|---|---|---|
| 共源 + 电流源负载 | −gm·(ro_n∥ro_p) | ro_n∥ro_p | 增益受 λ 限制；L↑ 增益↑ |
| 共源 + 二极管负载 | −gm_n/(gm_p + gds_n + gds_p) ≈ −gm_n/gm_p | 1/gm_p | 增益 = W/L 比，低但线性好、带宽大 |
| 共源 + 电阻 R_D | −gm·(R_D∥ro) | R_D∥ro | — |
| 源跟随 | gm·R_S/[1 + (gm + gmb)·R_S] ≈ 1 | 1/(gm + gmb)（低）| 体效应使增益略小于 1；输出电阻低 |
| 共栅 | +(gm + gmb)·R_D | 1/(gm + gmb)（低）| 输入电阻低；提高输出电阻用的就是它 |
| 共源共栅 | ≈ −gm₁·(gm₂·ro₂·ro₁) | ≈ (gm₂ + gmb₂)·ro₂·ro₁ ∥ ro_load | 增益高一层；要 Cascode 管的 Vov 作余量 |
| 差分对（尾电流 Iss，负载 R）| ±gm·R（gm = Iss/Vov）| 2R（差模）| 尾节点不是理想地时共模增益上升 |
| 五管 OTA | gm₁·(ro₂∥ro４) | ro₂∥ro４ | 电流镜负载把双端变单端 |

## 五、频率响应与稳定性

```
主极点      p₁ = 1/(R₁·C₁)，C₁ = C₁自有 + Cc·(1 + gm₂·R₂)      （Miller 倍增）
第二极点    p₂ ≈ gm₂/(2π·C_L)
右半平面零点 z = gm₂/(2π·Cc)；串调零电阻 Rz：z = 1/[2π·Cc(1/gm₂ − Rz)]，Rz = 1/gm₂ 时消掉
GBW        = gm₁/(2π·Cc)；SR = Iss/Cc；单位增益缓冲的 −3 dB 带宽 ≈ GBW
PM         ≈ 90° − arctan(GBW/p₂) − arctan(GBW/z)              （z 取幅值，RHP 零点再减）
           PM = 60° 要 p₂ ≈ 2.2·GBW；PM = 45° 要 p₂ ≈ GBW
噪声传输    闭环后输入等效噪声：环内前级噪声不变，后级噪声除以它之前的增益
```

## 六、反馈

```
回路增益    T(s) = β_fb(s)·A(s)              在闭环工作点 Q_cl 上算（见 analysis.md）
闭环增益    Af = A/(1 + T)；灵敏度 dAf/Af = (1/(1 + T))·dA/A
带宽        f_cl ≈ f_ug（单位增益反馈）；上升时间 ≈ 0.37/f_ug；ζ 由 PM 决定
稳定性      PM ≥ 45°（过冲 ≈ 20%）、PM ≥ 60°（过冲 ≈ 10%）、GM ≥ 10 dB
阻抗        串联反馈（电压相加）Rin ×(1+T)；并联反馈（电流相加）Rin /(1+T)
            电压取样 Rout /(1+T)；电流取样 Rout ×(1+T)
```

## 七、噪声

```
电阻        S_v = 4kTR                     （V²/Hz）
MOS 热噪声  S_id = 4kT·γ·gm（饱和，γ = 2/3）；线性区 4kT·gds（引擎：两区按饱和程度过渡）
闪烁噪声    S_id = KF·gm²/(W·L·Cox·f)   ⇔   S_vg = KF/(W·L·Cox)·1/f      （AF = 1）
输入等效    e_n² = Σ(各源到输出的增益)²·S源 / Gm²      （用伴随法算，不由模型估）
RMS         v_rms = √(∫ S df)；闪烁拐点 f_c：S_1/f(f_c) = S_thermal
经验        闪烁噪声 ∝ 1/(W·L)：输入管面积是第一旋钮；热噪声 ∝ 1/gm：输入管电流 / Vov 是第一旋钮
            负载（镜像）管的噪声除以 gm 的平方（Adm/Acm 的那一项）：降低负载 gm = 让负载管 Vov 大
```

## 八、摆幅、共模范围、功耗

```
输出摆幅    上限 = VDD − Vov(上管)；下限 = Vov(下管)；差分输出 ×2
输入共模    下限 = Vov(尾管) + Vov(输入管)（+源极电位）；上限 = VDD − Vov(负载) − Vov(输入管) − 余量
堆叠余量    每多一层共栅管，输出或输入范围就少一个 Vov（低压工艺里这是主要代价）
功耗        P = Σ(各支路电流)·VDD = I_total·VDD；静态为主
压摆率      SR = I_tail/Cc（Miller 运放）；第一级输出能给出的最大电流决定大信号速度
```

## 九、常数

| 量 | 值 |
|---|---|
| k（玻尔兹曼）| 1.380649e-23 J/K |
| q（电子电荷）| 1.602176634e-19 C |
| kT/q @ 27 °C | 25.86 mV |
| ε₀ | 8.854e-12 F/m |
| εox（SiO₂）| 3.45e-11 F/m（3.9 ε₀）|
| εsi | 1.04e-10 F/m（11.7 ε₀）|
| 4kT @ 300 K | 1.66e-20 J（V²·S，即 V²/Hz × Ω）|

## 十、工具里怎么查

- `cmos_help("devices")`：引擎实现的器件方程（连续一级模型、电容、噪声、工艺卡）。
- `cmos_help("stages")`：各类连接方式的结构、公式、要关注的变量。
- `cmos_analyze` 输出的“拓扑识别”块会按电路结构列出对应的手算公式和数值，并与 MNA 精确结果并列。
- 真值永远来自求解器；公式用于解释和量级核对。
