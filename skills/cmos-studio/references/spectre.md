# Spectre 复核与 Cadence 连接（cmos_spectre）

## 一、做什么

把当前网表（代入 `values`）导出成 Spectre 网表 → 放到**本机 VMware 里的 Cadence Spectre** 跑一遍（普通账号）→ 取回 PSF 结果 → 与引擎**逐项对照**，给出每个量的相对误差和每组的最大误差。

对照的双方是同一张网表、同一个工作点（Spectre 那边用引擎解出的闭环工作点做 `nodeset`），所以差异只来自**器件模型**和**数值方法**，不是偏置不同。

## 二、两种模型模式

| `models` | Spectre 那边用的器件 | 验证的是什么 | 期望的误差 |
|---|---|---|---|
| `level1` | 引擎自己的方程导出成 Spectre `mos1` 模型卡（每只管子一张：关闭它的电容和噪声，电容作为固定电容、噪声按 `kf·gm²/Id`、`af=1` 另给） | **数值方法**：直流牛顿、MNA、零极点、环路、噪声积分、阶跃 | 全部 ≤ 1%（实测：直流/器件参数 0.00%，\|T\| 与 PM 0.00%，A(s) ≤ 0.35%，噪声 ≤ 0.04%，阶跃 ≤ 1.4%） |
| `smic` | PDK 的 `n18` / `p18`（BSIM4 真实器件，含结面积/周长） | **引擎工艺卡的保真度**：一级模型逼近真实工艺到什么程度 | 见下表 |
| `auto` | 按工艺卡选：`textbook*` → level1；`smic018*` → smic | | |

**`smic` 模式下引擎（校准卡 `smic018_tt`）vs PDK 的典型差异**（两级米勒运放，2026-12 校准）：

| 量 | 典型差异 | 原因 |
|---|---|---|
| 直流节点电压 | ≤ 0.5% | 阈值/电流拟合残差 |
| 各管电流 | ≤ 1% | KCL 保证总和，分配靠 gm |
| 结电容 | ≤ 1.3% | 由 PDK 的 cjd 两点拟合 |
| gm | ≤ 8% | 速度饱和使真实 gm 比平方律低（一级模型用 θ 近似） |
| GBW、穿越频率 | 2–3% | gm 与电容的合成 |
| 相位裕度 | 1–2° | 同上 |
| 开环增益 | +5% | 第一级 gds 偏低（λ 拟合的是 Vds = VDD/2 处的局部值） |
| 增益裕度 | 2–3 dB | 第二级 gds |
| 噪声 | +10…25% | BSIM4 的热噪声系数与闪烁噪声形式不同 |
| 阶跃上升/建立 | ≤ 0.5% | 由 GBW、PM 决定 |

结论：**趋势、相对比较、调参方向可信；绝对值以 Spectre 为准**。差异比上表大得多时，先查是不是工作点没对上（看直流组）。

## 三、怎么用

```
cmos_spectre(path="circuits/ota.sp", values={"cc": "1.5p", "w6": "180u"}, models="smic")
```
| 参数 | 说明 |
|---|---|
| `values` | 代入的参数（通常是上一轮 `cmos_optimize` 的结果） |
| `models` | `auto` / `smic` / `level1` |
| `closed` | `true`（默认）：按闭环配置导出——单位增益反馈、参考电压用跟踪延拓得到的值、全部节点加 `nodeset`；`false`：开环（反相端接固定偏置） |
| `analyses` | 默认 `["dc","ac","stb","noise","tran"]`，可以只跑一部分 |
| `tran_ns` | 瞬态时长（ns），默认 200 |
| `wait` | 默认等结果（1–3 分钟）；`false` 放后台，`cmos_job` 取 |

Spectre 那边跑的分析：`dc`（`oppoint=rawfile` + `info what=oppoint` 取器件参数）、`ac`（100 Hz – 10 GHz，50 点/十倍程）、`stb`（反相端串 `iprobe` 断环，环路增益、相位裕度/增益裕度写文件）、`noise`（同频段，含每器件分解）、`tran`（驱动源在 1 ns 处加 1 mV 阶跃，`errpreset=moderate`）。

闭环是这样搭的：反相端断开后串入受控源 `EFB`，`v(反相端) = E + β·v(out)`，E 用引擎跟踪延拓得到的参考值，所有节点加 `nodeset` 指向引擎解出的闭环工作点——所以两边的直流工作点一致。

## 四、读对照表

```
【两级米勒运放：引擎（smic018_tt）vs Spectre（smic）】
  [直流]
    v(out)        0.90010     0.89985   V     0.03%
    ...
    ↳ 直流 最大相对误差 0.48%（v(n1)）
  [器件]
    M1.ids ...
  [开环 A(s)] / [环路] / [闭环 H(s)] / [噪声] / [阶跃]
各组最大相对误差：直流 0.48%；器件 7.9%；…
```
- 直流组大 → 偏置没对上或阈值拟合不够；
- 器件组里 gm 大 → 迁移率退化（θ）；gds 大 → 沟道长度调制；
- 环路组 PM/GM 大 → 看器件组里是谁（gm2、gds）；
- 噪声组大 → 正常（模型形式不同），看量级即可。

## 五、文件与虚拟机

- 导出的网表：`<工作区>/out/cmoslab/spec_*.scs`；原始 PSF：`out/spectre/<tag>/`；对照：`spec_*_compare.json`；日志 `spectre.log`。
- 虚拟机里只在 `/home/<user>/lab/cmoslab`（配置里的 `guest_dir`）下读写，用普通账号，不改已有文件，不自动关机；没开机时按需无界面启动（约 1 分钟）。
- 连接配置（`user`、`password`、`vmx`、`vmrun`、`model_lib` …）放在 **`config/cadence.local.json`**（已被 `.gitignore` 忽略），查找顺序：环境变量 `CMOSLAB_CONFIG` → 插件数据目录 → `<工作区>/config/` → 插件目录 `config/`。**密码不要写进对话、网表或文档。**
- PDK 模型：`/opt/SMIC18_2017/models/spectre/ms018_enhanced_v1p11_spe.lib` 的 `section=tt`；导出时 `include` 它。

## 六、局限

- 只导出 MOS、R、C、L、独立源、VCVS/VCCS；流控源（F/H）和 PDK 的电阻/电容模型不导出（后者要在网表里显式给 `r=`/`c=` 数值）。
- 子电路已展平；`.include` 的本地文件会展开，PDK 文件不存在就跳过（导出时再由 `model_lib` 提供）。
- 理想共模反馈（`.cmfb`）在 Spectre 里没有对应物：导出时把 drive 源固定为引擎解出的值，工作点一致，但没有共模环路（不复核共模稳定性）。
- 虚拟机没配置/没开机/vmrun 失败：工具直接报错，**不要反复重试**；把 `cmos_status` 的通道信息告诉用户。

## 七、进 Cadence 继续做

- `spec_*.scs` 可以直接在 ADE 里 `Simulation → Netlist → Load` 后跑，或在虚拟机命令行 `spectre spec_xxx.scs`。
- 当前 0.6.1 未注册 `cmos_writeback` 一键回写工具。确认最终尺寸后，可经用户授权通过 `cmos_gui_observe` / `cmos_gui_input` 在明确的 Virtuoso 测试副本中修改并核对，或由用户按修改表自行操作；不能保证通用自动创建 cellview。
