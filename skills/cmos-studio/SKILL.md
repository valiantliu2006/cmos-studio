---
name: cmos-studio
description: >-
  用 CMOS Studio 工具流分析、扫描、调参与复核 CMOS 模拟电路（运放、差分对、共源/共栅/折叠共源共栅、电流镜、缓冲器、基准等）。当用户描述一个电路或给出网表，要求看参数（W/L、gm、ro、增益、极点、相位裕度、噪声、摆幅、功耗……）、解释大信号偏置与小信号如何互相影响、扫描某个变量、按指标迭代调参、用 Cadence Spectre 复核、或生成电路与曲线面板、通过聊天观察/控制 Virtuoso GUI 时使用。触发词：CMOS、运放、差分对、调参、相位裕度、增益、GBW、噪声、摆幅、Spectre、Cadence、Virtuoso、实时界面、原理图、网表。所有数值来自 cmos_* 工具，不由模型估算。
---

# CMOS Studio：聊天入口的 CMOS 设计与调参

用户通过聊天发起任务，也可在实时工作台查看和修改配置：用一句话说需求，你调用 `cmos_*` 工具完成读网表 → 分析 → 扫描/灵敏度 → 迭代调参 → Spectre 复核 → 面板展示。
**所有物理数字必须来自工具返回**；公式只用来解释趋势、和工具结果互相印证。

## 课程任务

用户要求实验一至三、课程作业或批量验收时，先读 `cmos_help(topic="course")`。优先检查已有真实工程，按要求调用 `cmos_course` 生成独立候选，继续执行原生仿真、参数复核和报告。测试台、版图及实测步骤不能因生成了示意图而省略。

## 仅给设计要求时

优先读取 `cmos_help("design")`，调用 `cmos_design(request=用户明确的要求)`，在内部完成选型、网表复核与绘制。核实返回指标和原需求一致。未识别的指标要补充结构化约束或标为待验证。多个要求拆分处理。用户已有原网表时保留其真实层次与模型，使用下方 R10/R11 入口。禁止把模板尺寸当作实验原始值。

## 开工前

1. 先调 `cmos_status` 确认环境（工艺卡、示例、虚拟机通道是否可用）。
2. 需要查网表语法、指标名、公式时调 `cmos_help(topic)`：`workflow` `netlist` `metrics` `goals` `spectre` `analysis` `formulas` `devices` `stages` `schematic` `virtuoso-gui` `tuning` `display`。
   这些文件就在本技能的 `references/` 目录，也可以直接读。

## 标准流程

| 步骤 | 工具 | 要点 |
|---|---|---|
| 读懂电路 | `cmos_describe` | 用户给文件 → `path`；口头描述 → 先按 `references/netlist.md` 写网表再传 `text` |
| 基线 | `cmos_analyze` | 用户指定的数值放进 `values`；`bias_windows=true` 时附带各偏置电压的可调窗口 |
| 诊断 | `cmos_sensitivity` / `cmos_sweep` / `cmos_sweep2` | 回答“为什么不够”“对谁最敏感”“哪个区域有解” |
| 实时调参（默认） | `cmos_tune_start` → `cmos_tune_control` / `cmos_tune_edit` | 粗扫描（拉丁超立方）→ 偏置自愈 → LM 迭代；用户固定的量放 `locked` |
| 复核 | `cmos_spectre` | 本机 VMware 里的 Cadence Spectre；`models="smic"` 用 PDK 真实器件 |
| 展示 | `cmos_panel` | 自包含 HTML：电路图、器件表、波特图、零极点、阶跃、噪声、扫描、迭代轨迹 |

细则、参数说明、报告模板见 `references/workflow.md`。

## 必须遵守

- **用户设定的值是硬约束**：“W6 固定 200 µm”“CC 不动”→ `values` + `locked`；报告里写明哪些量被固定。
- **大信号与小信号一起看**：每个小信号量都以当前（闭环）工作点为前提；尺寸、电流一改，偏置就变，要重新分析，不能按比例外推（`references/analysis.md`）。
- **先粗后细**：高维多变量先用 `cmos_optimize` 的粗扫描找合理区域/起点，再做迭代细化；范围不清时先 `cmos_sweep2`。
- **调完复核**：关键设计跑 `cmos_spectre`；差异大先分清是模型误差（一级模型 vs PDK）还是设计问题。
- **阻塞就报告**：直流不收敛、虚拟机连不上 → 把报错原文和已有结果给用户并给出下一步，不反复重试、不猜着改。

- **电路图必须从解析后的网表生成。** 用 `cmos_panel(source=明确的结果)`，查看返回的宽版/窄版验收状态；异网交叉必须为 0，所有 D/G/S/B 及受控源端口必须保留。不允许通过模仿图形、删线、改变网络名来美化。局部不可无交叉布线时使用完全相同的网络标签；有警告则重新分析原网表而不是猜测。说明和回归测试见 `references/schematic.md`（`cmos_help(topic="schematic")`）。

## Virtuoso 聊天操作

用户请求打开、操作或实时显示 Virtuoso 时，读 `cmos_help(topic="virtuoso-gui")`，启动 `cmos_gui_control(action="start")`，若返回 CMOS_DISPLAY_OPEN，按下方统一显示规则用 Browser Use 展开工作台（直接 URL 仅备用）。调用 `cmos_gui_observe` 获取真正的 MCP 图像与 frame_id；依图像执行 `cmos_gui_input`，每次只执行一个操作，观察新图再继续，直至任务完成或遇到阻塞。不可盲操；窗口/画面变化时重新观察。命令和网表可完成的任务，优先使用确定性的分析/OCEAN/Spectre 工具，再通过 GUI 核对。仅执行用户明确授权的任务；未授权的删除、覆盖已有设计、登录凭据和系统级修改必须询问。用户说停止则调用 `cmos_gui_control(action="stop")`，不关闭 VM。

## 实时调参及共享配置

用户请求自动调参或可视化调参时，默认选择 `cmos_tune_start` 而不是旧浮窗，先读 `cmos_help(topic="tuning")`。按下方统一显示规则打开工作台，可在调参及 Virtuoso 间切换。用 `cmos_tune_control(action="status")` 查看进度和配置版本；人和 AI 通过同一配置修改目标区间、参数范围和固定值，AI 不得擅自放宽用户明确指定的约束。修改后旧计算在安全边界退出，新配置重新运行；不混用不同版本的结果。最终把 status 返回的结果 JSON 路径明确传给 cmos_panel。

## 统一显示与默认展开（必须遵守）

- 用户要求开启/显示插件工作台时（还未指定电路亦可）先调用 `cmos_display(action="open")`，这不启动 VM 或计算。
- 启动调参、GUI、生成报告或主动打开工作台时，若工具返回 `CMOS_DISPLAY_OPEN`，下一步使用 ZCode 官方 Browser Use 打开该完整本地 URL；已有工作台标签应复用并导航到指定视图，没有则新建标签（自动展开右侧面板）。确认实际页面可见后继续任务。不要只在聊天贴出 URL，也不要启动系统浏览器。
- 没有标记时尊重自动展开关闭设置。主动关闭窗口不停止 VM/计算；不因 status / observe / edit / 轮询而反复抢焦点。若无法使用官方 Browser Use，说明限制，提供手动 URL。详见 `cmos_help(topic="display")`。

## 逐级原理图只读预览（0.7.0）

用户要自动整理现有电路图时，优先获取原始网表/端子连接，以
`cmos_layout_plan(spec, output_name)` 生成真实求解器的 SVG 与 review.html。
应传入精确器件名、端子角色、真实网名、边界端口与显式 stages；不要猜测
原网表或把同名标签解释成物理金属线。每次使用新的 output_name。可按
display_groups 分图，向用户展示实际 SVG/HTML、端子映射和诊断。没有分级
输入时只能生成抽象标签图。不要宣称原理图预览已写入 Virtuoso 或物理签核。
需要准备原始 Virtuoso 工作副本时，只能先用
`cmos_native_schematic_dry_run` 校验完整真实来源与目标；它不执行任何
SKILL 或 CAD 写操作，具体输入和未验证项见 docs/NATIVE_SCHEMATIC_DRY_RUN_R4.md。

### 自动绘制需求驱动的电路（R10）
已有平坦候选或收到“根据确认网表自动绘制”时，先在内部确定候选电路网表，再调用 `cmos_netlist_drawing_prepare` 与 `cmos_confirmed_netlist_draw`，不把 stage/布局 JSON 工作转交用户。需要 Virtuoso 真正原生图时优先使用成熟的 Cadence SpiceIn 导入器，按 `cmos_help(topic="schematic")` 的新流程操作；必须严格区分 Xschem 实际网表读回和 Virtuoso 实机验收，后者只有真实日志与电气回读才能认定成功。

多 `.SUBCKT` / `X` 层次网表使用 `cmos_hierarchy_prepare` 和 `cmos_hierarchy_draw`（无需用户手写布局 JSON）；先内部确认来源、目标、参数和模型后再冻结。生成的层次导入网表及独立 Xschem 展开预览用途不同。`cmos_hierarchy_spicein_stage_guest` 仅复制已确认层次数据，实际 Virtuoso 导入须使用全新独立库、实际 PDK 映射及原生检查；导出回读 `cmos_hierarchy_compare_spice`，不可把仅文本比对当作实机通过。

在确认多个 `.SUBCKT` 的层次候选后，`cmos_hierarchy_draw` 可在实际安装 Xschem 时生成可编辑 native hierarchical .sch/.sym，检查 `native_xschem_hierarchy.comparison`。`EXACT_REAL_XSCHEM_HIERARCHY` 是已观察到真实 Xschem 的层次电气回读，不等于 Virtuoso/PDK/性能或物理验收。课程工作流原样保留，现场 Cadence 才是实机验收。
