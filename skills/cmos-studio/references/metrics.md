# 指标名与单位（cmos-studio）

`cmos_analyze` 返回的 `metrics`、`cmos_sweep` 的 `metrics`、`cmos_optimize` 的 `goals` 都用下面这些名字。

## 一、单位换算写法

指标名可以带 SI 倍率：`power_mw` = `power_uw`/1000，`gbw_mhz` = `gbw_hz`/1e6，`rout_kohm` = `rout_ohm`/1000。
倍率写法同 SPICE（`k meg g m u n p f`），单位写在最后：`_hz _ohm _v _a _w _s _f _m2 _db _deg _pct _v_us`。

## 二、开环（差分输入到输出）

| 名字 | 含义 | 单位 |
|---|---|---|
| `gain_db`（别名 `a0_db`） | 开环直流增益 20·log10\|A₀\|（差分） | dB |
| `gbw_hz`（别名 `fug_hz`） | 单位增益带宽：\|A(jω)\| 首次降到 1 的频率 | Hz |
| `p1_hz` `p2_hz` | 开环第一、第二极点（按 \|s\| 排序，全部极点在 `poles` 里） | Hz |
| `z1_hz` `z1_rhp` | 最低的零点及其是否在右半平面（1 = 右半平面） | Hz / — |
| `z_rhp_hz` | 最低的右半平面零点（没有为空） | Hz |
| `rout_ohm` | 输出电阻（输入源置零，输出端加测试电流） | Ω |
| `rin_ohm` `cin_pf` | 第一个输入端的电阻与电容 | Ω / pF |
| `cmrr_db` | 共模抑制比 \|Adm/Acm\| | dB |
| `psrr_db` | 电源抑制比 \|Adm/Add\|（电源节点到输出） | dB |

## 三、环路（β 由网表 `.beta` 给，默认 1）

| 名字 | 含义 | 单位 |
|---|---|---|
| `pm_deg` | 相位裕度（在穿越频率处 180° + ∠T） | ° |
| `gm_db` | 增益裕度（相位到 −180° 处 −20·log\|T\|） | dB |
| `f_ug_hz` | 穿越频率（\|T\| = 1） | Hz |
| `t_dc_db` | 低频环路增益 20·log\|β·A₀\| | dB |
| `cl_stable` | 闭环没有右半平面极点 → 1，否则 0 | — |
| `cl_gain_db` | 闭环直流增益 | dB |
| `cl_bw_hz` | 闭环 −3 dB 带宽 | Hz |
| `cl_peaking_db` | 闭环幅频峰化（相对低频） | dB |
| `cl_zeta` | 闭环主极点对的阻尼比 ζ（单实极点为空） | — |
| `cl_rise_ns` | 闭环阶跃 10–90% 上升时间 | ns |
| `cl_overshoot_pct` | 闭环阶跃过冲 | % |
| `cl_settle_ns` | 闭环阶跃 2% 建立时间 | ns |

## 四、噪声（输入等效，按开环增益折算到输入）

| 名字 | 含义 | 单位 |
|---|---|---|
| `en_1k_nv` | 1 kHz 处的输入等效噪声 | nV/√Hz |
| `en_floor_nv` | 热噪声底（带内最低点） | nV/√Hz |
| `flicker_hz` | 闪烁噪声拐点（噪声底升高 √2 倍处） | Hz |
| `noise_rms_uv` | 输出噪声 RMS（闭环稳定时按闭环输出积分，否则开环输出），10 Hz – `noise_fmax_hz` | µV |
| `noise_closed` | 1 = `noise_rms_uv` 是闭环输出噪声 | — |
| `noise_fmax_hz` | 噪声积分上限（约 100×GBW） | Hz |

## 五、大信号与偏置

| 名字 | 含义 | 单位 |
|---|---|---|
| `power_uw`（`power_mw`） | 电源提供的总功耗 | µW |
| `idd_ua` | 电源电流 | µA |
| `swing_v` | 输出摆幅（差分输出时两端之和） | V |
| `vout_lo_v` `vout_hi_v` | 输出摆幅上下限（哪只管子退出饱和见 `swing.limit_lo/hi`） | V |
| `icmr_lo_v` `icmr_hi_v` | 输入共模范围 | V |
| `sr_v_us` | 压摆率（拓扑识别给出的 I/C 估计，识别不出为空） | V/µs |
| `margin_min_mv` | 所有导通管子里最小的饱和余量 \|Vds\| − Vov（负数 = 有管子没饱和） | mV |
| `vov_min_mv` `vov_max_mv` | 导通管子里过驱动电压的最小 / 最大值 | mV |
| `area_um2` | 所有 MOS 的沟道面积之和 W·L·nf·m | µm² |
| `residual_hard` | 直流不收敛 / 网表求值失败时 = 1000，否则没有这个键 | — |

## 六、默认方向（目标里没写 ≥ ≤ 时按这个猜）

越小越好：`power*` `idd*` `cl_peaking*` `cl_overshoot*` `cl_settle*` `cl_rise*` `en_1k*` `en_floor*` `noise_rms*` `flicker*` `area*`
越大越好：其余（`gain_db` `gbw_hz` `pm_deg` `gm_db` `swing_v` …）。不确定时把 `>=` / `<=` 写全。

## 七、器件表（`devices`）

每只管子：`name type w l nf m d g s b vgs vds vsb vth vov id region region_cn sat_margin_mv gm gds gmb ro gain ft_hz cgs cgd cgb cdb csb sn_th sn_fl vdsat`。
PMOS 的电压、电流都存幅值（与 NMOS 同号），`id_signed` 才是真实方向（流入漏极为正）。

## 八、灵敏度（`cmos_sensitivity` 默认指标）

`gain_db gbw_hz pm_deg gm_db power_uw margin_min_mv rout_ohm p1_hz p2_hz idd_ua area_um2`；每个指标给出对各设计变量的归一化灵敏度 S = (∂M/M)/(∂x/x)。

## 九、读数提示

- `gain_db`、`gbw_hz`、`pm_deg` 都在**闭环工作点**上算（反馈把输出拉回参考值，工作点与“反相端接固定偏置”时不同，见 `analysis.md`）。
- `pm_deg` 是从反相端断开环路的单回路裕度；环里有多个反馈（共模反馈、嵌套）时要分别看。
- `noise_rms_uv` 的积分上限随 GBW 变，比较两次设计的噪声时看清频带。
