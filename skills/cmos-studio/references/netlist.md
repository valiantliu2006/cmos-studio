# 网表语法（cmos-studio）

同时认 SPICE 和 Spectre 两种写法。一个最小可用的网表只要三样：**工艺**、**元件**、**输出节点**；要调参再加 **可调变量** 和 **目标**。

## 一、最小例子（两级米勒运放）

```spice
* 两级米勒运放
.process textbook18

.param iss=100u  tune min=20u max=400u unit=A
.param cc=1p     tune min=0.2p max=5p unit=F
.param vb2=0.74  tune min=0.55 max=1.1 log=false unit=V
.param w6=200u   tune min=50u max=1m unit=m

VDD vdd 0 1.8
VINP inp 0 0.9 AC=1
VINN inn 0 0.9 AC=1
ISS tail 0 {iss}
M1 n1 inp tail 0 NMOS W=20u L=1u
M2 n2 inn tail 0 NMOS W=20u L=1u
M3 n1 n1 vdd vdd PMOS W=40u L=1u
M4 n2 n1 vdd vdd PMOS W=40u L=1u
M6 out n2 vdd vdd PMOS W={w6} L=1u
M7 out vb2 0 0 NMOS W=90u L=1u
CC out n2 {cc}
CL out 0 2p

.out out
.in VINP VINN

.goals
gain_db >= 60
gbw_mhz >= 10
pm_deg >= 60
power_mw <= 2
.end
```

## 二、数值与单位

与 SPICE 习惯一致：`m` = 毫，`meg` = 兆（**不是** `M`），`u` = 微，`n` `p` `f` `k` `g` `t`。单位字母可以跟在后缀后面并被忽略（`10pF`、`5uA`、`1kOhm`）。指数形式不能再带后缀（`1e-12` 可以，`1e-12p` 不行）。

## 三、指令

| 语句 | 作用 | 说明 |
|---|---|---|
| `.process <名>` | 工艺卡 | `textbook18`（教科书 1.8 V）、`textbook05`、`smic018_typ`（量级估计）、`smic018_tt`（由 PDK 校准） |
| `.tech <名>` | 工艺名（导出 Spectre 时用） | 如 `smic018`；`.include` 里含 `smic18` 时自动设为 smic018 |
| `.title <标题>` | 标题 | 也认第一行注释里的标题 |
| `.param 名=值 [tune min= max= unit= log= lock label= group=]` | 参数 / 可调变量 | 见下 |
| `.out <节点> [<节点2>]` | 输出节点 | 必须有；给两个节点 = 差分输出 |
| `.in <源名或节点> …` | 输入源 | 不写就自动识别：带 `AC` 的电压源；一个也没有就取直接驱动 MOS 栅极的电压源（名字像偏置的 VB*/VCM/VREF 不算）。结果里会注明“自动识别” |
| `.beta <值>` | 反馈系数 β | 默认 1（单位增益反馈） |
| `.supply <节点>` | 电源节点 | 默认自动找；功耗按它统计 |
| `.cmfb sense=<节点> drive=<偏置源> [target=<值>]` | 理想共模反馈 | 把 sense 节点的直流拉到 target（默认 0），靠调 drive 源实现，并入牛顿系统 |
| `.goals … .end` | 设计目标 | 每行一条：`指标 op 值`，见 `goals.md` |
| `.model <名> <类型> VTO=… KP=…` | 一级模型覆盖 | 支持 VTO KP LAMBDA GAMMA PHI TOX LD THETA CGSO CGDO CGBO CJ MJ CJSW MJSW PB KF AF |
| `.ic 节点=电压` | 直流初值 | 不收敛时给提示 |
| `.option warn_vov=0.08` | 选项 | `warn_vov`：过驱动电压低于它就警告 |
| `.include <文件>` | 包含另一张网表 | 本地文件会展开；PDK 的 model 文件不存在时跳过并记录 |
| `.subckt 名 节点… [参数=值]` … `.ends` | 子电路 | 实例 `X1 (a b c) 名 w=10u`，展平处理；实例可带 `tune` |
| `.ac .dc .tran .save .lib .temp …` | 仿真控制语句 | 跳过并记录在 `cmos_describe` 的“已跳过”里（分析种类由工具决定） |

注释：行首 `*`、`#`、`//`，或 `/* … */`。续行以 `+` 开头。名字不分大小写（内部按小写存）。

## 四、可调变量（`.param … tune`）

```spice
.param cc=1p  tune min=0.2p max=5p unit=F label=补偿电容
```

| 项 | 含义 |
|---|---|
| `min` `max` | 允许范围（扫描、优化都在这里面）。不写就取当前值的 1/5…5 倍（对数）或 ±25%（线性），结果里会注明 |
| `log=true/false` | 坐标。**电压（unit=V）默认线性，其余默认对数**；显式写 `log=false` 才改成线性 |
| `lock` 或 `fixed` | 用户固定，优化器不动（`cmos_optimize` 的 `locked` 参数等效） |
| `unit` | 显示用：`m`（长度）、`A`、`F`、`V`、`ohm` |
| `label` | 面板上的名字 |
| `group` | 匹配组（同组管子按同比例缩放） |

参数可以引用别的参数，支持 `+ - * / **`、`sqrt exp log log10 abs min max pow tanh atan`，常量 `pi e kB q`：
`.param wn=2*win`、`.param cl={cc*10}`、`W={wn} L={lin}`。

## 五、元件

**MOS（SPICE 写法）**：`M<名> 漏 栅 源 衬底 模型 [W= L= NF= M= AD= AS= PD= PS=]`
- 节点顺序 `d g s b`；模型名认 `NMOS`/`PMOS`、`nmos`/`pmos`，以及工艺卡里的别名（`smic018_*` 卡里 `n18`/`p18`）。
- `W` 是**单指宽度**；总宽 = W·nf·m（`nf` 指数、`m` 并联个数，电流都按总宽成比例）。导出给 Spectre 的 PDK 器件（`n18_ckt`/`p18_ckt`）时自动换成总宽度。
- `ad as pd ps` 给了就用给定的结面积/周长；没给用工艺卡的默认值（按栅宽）。
- 也认 Spectre 写法：`M1 (d g s b) n18 w=20u l=1u`。

**无源 / 源**
| 写法 | 说明 |
|---|---|
| `R1 a b 1k`、`C1 a b 2p`、`L1 a b 1n` | 值可以是参数或表达式 `{rz}` |
| `VDD vdd 0 1.8`、`VINP inp 0 0.9 AC=1` | 直流值 + 交流幅度；`AC=1` 的源被当作输入 |
| `ISS tail 0 100u` | 电流源：从第一个节点流向第二个节点（`ISS tail 0 100u` = 从 tail 流向地，即尾电流） |
| `E1 out+ out- in+ in- 增益`（VCVS）、`G1 out+ out- in+ in- 跨导`（VCCS） | 受控源 |
| `F1 a b V名 增益`（CCCS）、`H1 a b V名 电阻`（CCVS） | 控制量是某个电压源的电流 |
| Spectre：`VDD (vdd 0) dc=1.8`、`R1 (a b) r=1k`、`Vin (in 0) dc=0.9 mag=1`、`port`（理想源 + 串联电阻，默认 50 Ω） | 括号节点 + `key=value` |

**PDK 电阻/电容**（如 `rppor`、`mimcap`）：引擎没有它们的模型，要显式给数值：`R1 (a b) rppor r=1k`、`C1 (a b) mimcap c=2p`。

## 六、约定与技巧

- 每个节点都要有直流通路到地（纯电容节点直流无解，会报“没有直流通路”）；必要时加大电阻。
- 衬底接法要写清楚（NMOS 接地、PMOS 接 vdd），体效应和结电容都按它算。
- 电流源的方向：`I<名> n+ n- 值`，电流从 n+ 流到 n-。
- 优化器只能动 `.param … tune` 的量；直接写在元件行里的数字是固定的。
- 例：`examples/two_stage_miller.sp`。
