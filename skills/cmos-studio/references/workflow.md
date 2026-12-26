# cmos-studio 工作流与工具用法

用户不用面板：一句话说需求，助手调用 `cmos_*` 工具完成 **读网表 → 分析 → 扫描/灵敏度 → 迭代调参 → Spectre 复核 → 面板**。
所有物理数字都来自工具返回；公式（`formulas`、`stages`）只用来解释趋势、和工具结果互相印证。

## 一、原则

1. **数字只来自工具。** 增益、GBW、相位裕度、噪声、摆幅、功耗……一律以 `cmos_analyze` / `cmos_optimize` / `cmos_spectre` 的返回为准。
2. **用户设定的值是硬约束。** “W6 固定 200 µm”“总电流不超过 200 µA”“CC 不许动”→ 写进 `values`，并把不许动的量放进 `locked`（或 `bounds` 只留一个点）。报告里写明哪些量被固定。
3. **先理解再调参。** 动手优化前先 `cmos_analyze` + `cmos_sensitivity`，说清楚“现在是多少、差在哪、对谁最敏感”，再调。
4. **大信号与小信号一起看。** 每个小信号量都以**当前（闭环）工作点**为前提；尺寸、电流一改，偏置就变，要重新分析而不是按比例外推（`analysis.md`）。
5. **先粗后细。** 高维多变量先用粗扫描找合理区域和起点，再做迭代细化；范围不清时先 `cmos_sweep2` 看地形。
6. **调完复核。** 关键设计跑 `cmos_spectre`；差异大先分清是模型误差（一级模型 vs PDK）还是设计问题（`spectre.md`）。
7. **阻塞就报告。** 直流不收敛、虚拟机连不上：把报错原文和已有的部分结果给用户，提出下一步（改范围 / 给初值 / 换模型），不反复重试、不猜着改。

## 二、工具一览

| 工具 | 做什么 | 关键参数 |
|---|---|---|
| `cmos_status` | 环境自检：插件位置、工作区、工艺卡、示例、虚拟机通道（不显示密码） | — |
| `cmos_help` | 本套参考文档 | `topic`：workflow / netlist / metrics / goals / spectre / analysis / formulas / devices / stages |
| `cmos_describe` | 读懂网表：工艺、可调变量（范围、对数/线性、是否锁定）、输入输出、目标、元件 | `path` 或 `text`，`process` |
| `cmos_analyze` | 一组参数的完整分析：直流工作点 → 在工作点上重新线性化 → 开环/环路/闭环/噪声/摆幅/共模范围/拓扑识别 | `values`、`bias_windows` |
| `cmos_sweep` | 扫一个变量看指标怎么变，给出每个指标的最优点 | `variable` `lo` `hi` `n` `log` `metrics` `full` |
| `cmos_sweep2` | 两个变量的网格，记录一个指标（看“哪个区域有解”） | `var1` `var2` `metric` |
| `cmos_sensitivity` | 偏置 ↔ 小信号：gm/gds 对 Vgs/Vds/Vsb 的灵敏度、增益对每只管子的弹性、指标对设计变量的灵敏度、偏置窗口 | `names` `metrics` |
| `cmos_optimize` | 迭代调参：拉丁超立方粗扫描 → 偏置自愈 → LM 迭代；默认放后台 | `goals` `variables` `bounds` `values` `locked` `n_scan` `n_seeds` `time_budget` `wait` |
| `cmos_loop_reset` / `cmos_iterate` | **步进设计循环**：助手一步步来——每步“分析当前数值 → 判定目标 → 按灵敏度给下一组建议”。`apply=true` 采纳建议作为当前值；`values` 里也可以直接塞助手手改的数值。全部历史落盘，浮窗实时显示 | `goals` `values` `locked` `apply` `step` |
| `cmos_loop_server` | 迭代浮窗的 localhost 服务；返回 loop.html 的 URL，浏览器打开即实时刷新（每 1 s） | `action`（start / stop） |
| `cmos_vm` | 查看与操作虚拟机：`screenshot`（客户机截屏拉回，助手直接看图）、`exec`（跑 shell）、`ocean`（跑 OCEAN 脚本）、`status` / `start` / `view`（自动刷新的 vmview.html 浮窗） | `action` `command` |
| `cmos_gui_control` | 启动/查询/停止只读实时预览（ZCode 内置浏览器 URL） | `action` `interval` |
| `cmos_gui_observe` | 实际 MCP PNG + 一次性 frame_id | 无 |
| `cmos_gui_input` | 输入单步鼠标/键盘操作并返回新图 | `frame_id` `action` 坐标/键值 |
| `cmos_spectre` | 导出到 VMware 里的 Cadence Spectre 跑一遍，与引擎逐项对照 | `models`（auto / smic / level1）`analyses` `closed` `wait` |
| `cmos_calibrate` | 用 PDK 单管数据拟合一级模型工艺卡（约 4 分钟，一般不用重跑） | `types` `jobs` |
| `cmos_job` / `cmos_jobs` | 查后台任务 | `job_id` |
| `cmos_panel` | 生成展示面板（自包含 HTML：电路图、器件表、波特图、零极点、阶跃、噪声、扫描、迭代轨迹） | `out_dir` `source` `title` |

通用约定：

- `path` 相对工作区（`ZCODE_PROJECT_DIR`），也可以直接给插件 `examples/` 里的文件名；或者不给文件，直接传 `text`（网表正文）。
- `values`、`lo`、`hi`、`bounds` 里的值可以带 SPICE 单位：`"2p"`、`"10u"`、`"1meg"`、`"0.3pF"`。
- 工具返回的都是 markdown 文本；完整结果（曲线、全部指标）落在 `<工作区>/out/cmoslab/*.json`，面板从那里取。
- 耗时：`cmos_analyze` 约 0.5–1 s；`cmos_optimize` 默认最多 120 s（后台）；`cmos_spectre` 1–3 分钟（虚拟机没开会按需无界面启动，约 1 分钟）。

## 三、标准流程

### 第 0 步：环境
`cmos_status`。看三件事：有哪些工艺卡（`textbook18` 教科书参数；`smic018_tt` 由 PDK 校准）、示例网表、虚拟机通道是否就绪。虚拟机通道没配置不影响前四步。

### 第 1 步：拿到网表
- 用户给了文件 → `cmos_describe(path)`。
- 用户口头描述电路 → 按 `netlist.md` 写成网表，先 `cmos_describe(text=...)` 检查能解析、变量范围合理，再保存到工作区（建议 `<工作区>/circuits/*.sp`），之后都用 `path`。
- 用户给了 Cadence/Spectre 网表 → 解析器认识 Spectre 语法（括号节点、`dc=`、`w=` `l=`、`include` 被跳过并记录）。模型名 `n18`/`p18` 自动映射到工艺卡里的 NMOS/PMOS。

### 第 2 步：基线分析
`cmos_analyze(path, values=用户指定的值)`。读四块：
1. **直流**：收敛情况、功耗、每只管子的 Vgs/Vds/Vov/Id/区域/饱和余量。有“⚠ 未饱和”先解决偏置，再谈增益。
2. **开环/环路**：增益、GBW、p1/p2/零点、PM/GM/穿越频率。
3. **闭环**：是否稳定、带宽、ζ、上升/过冲/建立。
4. **摆幅 / 共模范围 / 噪声**，以及受限于哪只管子退出饱和。

### 第 3 步：诊断（为什么不够、该动谁）
- `cmos_sensitivity`：指标对设计变量的灵敏度（动 2% 指标变多少）、直流增益对每只管子 gm/gds 的弹性、gm/gds 对偏置的对数灵敏度、各偏置电压的可调窗口。
- `cmos_sweep`：单变量趋势与最优点；`cmos_sweep2`：两个变量的可行域地形（例如 vb2 × w7 看 PM ≥ 60 的区域）。

把结论说给用户：“PM 不够是因为第二级跨导太大、补偿电容偏小 → 建议把 cc 从 1 pF 往上扫 / w6 往小调”。

### 第 4 步：调参（粗扫描 → 迭代）
`cmos_optimize(path, goals=[...], values={...}, locked=[...], bounds={...})`，默认放后台，拿到 `job_id` 后隔一会儿 `cmos_job(job_id)`。
- `goals` 覆盖网表里的 `.goals`（写法见 `goals.md`）；`variables` 只优化这些变量；`bounds` 临时改范围。
- 结果里看：是否全部达成、迭代轨迹（F 和各指标怎么变）、粗扫描的不可行原因统计（哪只管子退出饱和、偏向范围的哪一侧）、顶在边界上的变量（`active_bounds`——范围可能要放宽）。
- 没达成的目标不要硬凑：结合 `cmos_sweep2` 的地形，向用户说明是范围不够还是指标互相矛盾（例如功耗与 GBW），请用户决定取舍。

### 第 4b 步：步进循环（助手逐步驱动，不用黑盒优化器）
用户想看到每一步怎么改时用这个，不用 `cmos_optimize` 一口气跑完：
1. `cmos_loop_reset(goals=[...], locked=[...])` 开会话；
2. 反复 `cmos_iterate`：每步返回“当前指标 vs 目标 + 下一组建议数值（哪只管子、从多少改到多少、为什么）”；
3. 我可以采纳（`apply=true`）、否决或手改（把想要的数值放进 `values` 再调）——**每一步由助手判断，插件不做主**；
4. `cmos_loop_server` 返回的 localhost 链接是实时浮窗：目标轨迹、当前数值、每步建议，浏览器开着就行。
步长 `step` 0.1 稳妥、0.2 激进；目标达成后循环结束，最后跑一次完整 `cmos_analyze` 确认。

### 第 4c 步：看虚拟机画面、代替用户操作
`cmos_vm(action="screenshot")` 把 VM 桌面截屏拉回本地，助手直接看图（Virtuoso 开了什么、哪个窗口在跑），再决定下一步：
- 命令级操作走 `cmos_vm(action="exec", command=…)` / `action="ocean"`（可靠，优先用）；
- `cmos_vm(action="view")` 生成自动刷新的 vmview.html，用户浏览器里就是 VM 实时画面；
- 聊天驱动 GUI：`cmos_gui_control(action="start")` 开预览 URL；ZCode 内置浏览器同步显示；`cmos_gui_observe` 取真实图像与 frame_id，`cmos_gui_input` 单步操作并返回新图像，循环直到任务完成。详细条件和安全规则见 `cmos_help(topic="virtuoso-gui")`。

### 第 5 步：复核
`cmos_spectre(path, values=调好的值, models="smic")`。看对照表里每组的最大相对误差（`spectre.md` 有各组的合理量级）。虚拟机问题不要反复重试。

### 第 6 步：展示
`cmos_panel(source="optimize")`（或 `latest` / `analysis` / `sweep` / `spectre`）生成面板；把返回的文件路径和引用方式给用户。检查返回的电路图验收：两种布局的异网交叉均为 0；若快照不完整，重新运行对应工具。不要借用其他分析的原理图。详见 `cmos_help(topic="schematic")`。

### 第 7 步：回写 Virtuoso（可选）
调好以后如果要进 Cadence：`cmos_spectre` 导出的网表在 `out/cmoslab/spec_*.scs`，可以直接在 ADE 里导入；回写原理图的 `cmos_writeback` 见 `spectre.md`。

## 四、调参策略细则

1. **先固定、后自由。** 用户明确给了的量先锁定，其余交给优化器；调完再把锁定的量放开做一次 `cmos_sweep`，告诉用户“如果这个量也能动，还能再好多少”。
2. **先偏置、后尺寸。** 尺寸变了偏置往往不再合适。优化器内置“偏置自愈”（只动电压型偏置变量，把最差饱和余量拉回可行平台），但网表里要把偏置电压写成可调变量（`.param vb2=0.74 tune min=0.55 max=1.1 log=false unit=V`）才能自愈。
3. **对数坐标。** W、L、电容、电流按对数坐标采样；电压偏置按线性坐标（`unit=V` 自动线性）。
4. **起点要多。** `n_seeds`（默认 3）个起点各做 LM；非凸问题一个起点容易卡在局部。
5. **隐含约束。** 标称设计里导通的管子在新设计点上仍要导通且饱和余量 ≥ 50 mV（`margin_min_mv`）、闭环无右半平面极点、直流收敛。不想要可在网表 `.goals` 外用 `constraints` 改（API 层）。
6. **验证最优解。** 拿优化结果的 `values` 再调一次 `cmos_analyze`（完整分析，含噪声、阶跃、摆幅），确认不是快速分析的假象。

## 五、报告模板

```
【结论】指标全部达成 / 未达成：xxx
  当前：增益 xx dB，GBW xx MHz，PM xx°，功耗 xx µW，摆幅 xx V，噪声 xx nV/√Hz @1 kHz
  固定量：iss = 100 µA（用户要求）；其余 xx 个变量由优化器调整
【怎么到的】基线 → 粗扫描 xx 点（可行 xx 点，不可行原因：…）→ 迭代 xx 步，F 从 xx 降到 xx
【设计点】每只管子的 W/L、Vov、Id、gm/gds、区域（来自 cmos_analyze）
【复核】Spectre：直流 ≤ x%，GBW x%，PM xx° vs xx°（smic 真实器件）
【文件】out/cmoslab/optimize.json、spec_xxxx_compare.json、面板 …
【下一步】可选的改进 / 需要用户决定的取舍
```

## 六、常见问题

| 现象 | 看哪里 | 处理 |
|---|---|---|
| 直流不收敛 | summary 里的失败节点/器件、`nodes` | 检查偏置是否自相矛盾（电流源没通路、源接错）、给 `.ic` 初值、缩小扫描范围 |
| “M2 退出饱和” 一大片 | 粗扫描的不可行原因 | 偏置电压没写成可调变量，或范围不含可行平台 → 改 `.param … tune` 范围 |
| PM 达标但闭环过冲大 | `cl_overshoot_pct`、`cl_peaking_db` | 有右半平面零点或次极点靠近穿越频率；把 `cl_overshoot_pct <= 10` 加进目标 |
| Spectre 与引擎差很多 | 对照表哪一组差最大 | 直流差 → 偏置不同（nodeset）；ac 差 → 模型（一级 vs BSIM4），换 `models` 理解差异来源 |
| 后台任务查不到 | `cmos_jobs` | 服务重启时还在跑的任务会丢；结果跑完的都在 `out/cmoslab/jobs/` |
| 虚拟机连不上 | `cmos_status` 的通道信息 | 原样告诉用户（vmrun 路径、是否开机、账号配置），不要重试超过一次 |

## 实时调参（推荐）

用户请求实时可视化或自动调参时走 `cmos_tune_start`、`cmos_tune_control`、`cmos_tune_edit`，不要仅使用旧迭代浮窗。完整说明见 [tuning.md](tuning.md)。
