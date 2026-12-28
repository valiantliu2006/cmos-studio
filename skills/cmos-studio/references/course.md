# 自动执行 CMOS 课程实验

从当前工作区的实验指导书和可复现工程开始。用户要求执行时直接操作，按现有约束完成能做的全部任务。不要把写网表、定坐标或手抄数值交给用户。未指定范围时处理三项实验。下列参数是内置教学配置，具体课程以工作区手册及用户补充为准。原工程只读，设计和仿真在本地新目录及独立工作库进行，不进行外部提交。

## 1　自检与断点

- 调用 `cmos_status()`，确认当前实际版本、项目目录、模型、输出目录与虚拟机连接。查看 `cmos_help(topic="design")`、`cmos_help(topic="schematic")` 和 `cmos_help(topic="spectre")`。不要输出凭据或复制配置。按工作区提供的权限使用已配置的 Cadence、PDK 和普通用户图形会话。
- 查找手册、原始 cellview、ADE 配置、网表、PSF、日志、仿真条件和历史验收记录。记录原路径、时间、顶层、模型角、温度、供电、激励、负载和网表摘要。来源冲突时分别保留，按实际运行记录确定电路。确认已有真实设计时，原图和原仿真是恢复依据。所有新模板仅供比较。
- 若已有本任务的清单，核实源摘要和条件后从未完成项继续，不重复覆盖成功实验。否则调用 `cmos_course(experiment="all",search="de",n_scan=24)`，也能按 exp1、exp2、exp3 分开调用。此工具只在新目录建立候选、网表、原理图和验收清单，不启动虚拟机。返回的目录内有 manifest.json 和 review.html，清单内路径均相对该目录。读清单，逐项检查 ERROR 及未达标项。自动展开标记出现时用 ZCode 官方浏览器打开相应 URL，复用工作台。
- 在运行目录另建 evidence、reports 和 progress.json，原始清单保持不变。进度按实验和项目记录来源、方法、目标、实测值、单位、条件、工具、原始文件与图片路径、结果和失败原因。每次运行后落盘。不能从缺失日志推断成功。状态分为通过、未通过、受阻、未运行。教学模型或理想逻辑单独列为预审。

## 2　生成、调参和原生复核

- 优先核对已有真实网表。新设计可用 `cmos_design` 单独重跑。原有平坦电路走 cmos_netlist_drawing_prepare 与 cmos_confirmed_netlist_draw，层次电路用 cmos_hierarchy_prepare 与 cmos_hierarchy_draw。内部明确模型、端口和参数，冻结后同一摘要绘图。检查每个实例及 D/G/S/B、体端、端口方向和子电路映射。未决尺寸不得作为实测电路导入。generic 需再审图面。对于已确认的层次来源，若现场安装 Xschem，`cmos_hierarchy_draw` 还会生成可编辑逐 cell `.sch/.sym` 与实际层次 SPICE 回读；`EXACT_REAL_XSCHEM_HIERARCHY` 仅为独立电气一致性证据，不能替代实际 Virtuoso/PDK。保留同目录所有子图/符号，缺 Xschem 则继续原生 Cadence 流程，不擅自安装软件。
- 模拟候选读 design.sp 和清单内 requirements.goals。用 cmos_describe、cmos_analyze 建立基线，用 cmos_sensitivity 找出主要影响项。调用 cmos_tune_start(path=实际设计网表路径,goals=核准的目标,search="de",n_scan=60,time_budget=120)。轮询 cmos_tune_control(action="status") 至完成。先锁定已规定的电源、负载和参数。用同一 revision 的 latest.values 和 config.goals，传原 family、原要求、供电负载、requirements.model_card、requirements.miller_sizing 及 search="off" 给 cmos_design 复算并重绘。已有工程只向副本回填，重新导出后再比对。不要将模板回填替换原工程。工作点失败时先修复偏置，再调增益和带宽。保留每轮的失败记录及最佳可行方案。连续三轮无实质改善就记录差距和限制，继续其他任务，不降低指标。
- 若可访问真实环境，在工作库核实 PDK 的模型、器件、指宽和总宽、端子、单位与全局地映射，再用原生工具导入或绘制、检查并保存。SpiceIn 暂存只复制文件；导入后检查日志、schCheck、原生导出和端口回读。层次回读可用 cmos_hierarchy_compare_spice。GUI 操作前 cmos_gui_control、cmos_gui_observe，按最新 frame_id 一步一次输入并复核，禁止盲点或在原库保存。
- 使用实际 ADE、OCEAN、Spectre 和课程认可的工艺流程完成测试。cmos_spectre(models="smic") 仅用于其支持的电路和已配置模型，先核对导出的激励、反馈和负载是否符合该测试。阶跃测试不能替代要求的正弦瞬态。真实模型不可用时，保留可执行测试台和明确缺项，继续其他电路。绝不将工具成功退出、图片、历史数字或模型估计当作本轮实机验收。

## 3　逐项实验

1. exp1 对共源、共栅、源极跟随、共源共栅分别计算和仿真。内置条件为 1.8 V、5 kΩ 负载。核实所有 MOS 的直流区间与饱和裕量、输入输出波形、相位和带载中频增益。共源、共栅、共源共栅需严格大于 16 dB。跟随器的 −3 dB 只是内部搜索参考。补测共源输入、输出阻抗。比较四种结构的增益、阻抗、摆幅、偏置与用途。
2. exp2 分开制作理想闭环、两级 Miller 核心及实际闭环测试台。按指导书核对反馈和输入极性。差模增益由输出除以实际差分输入计算。检查 1 pF 负载下开环低频增益大于 54 dB、相对低频下降 3 dB 带宽至少 1.2 MHz、相位裕度至少 45°、单位增益交越 0.6 至 1 GHz、共模范围覆盖 0.7 至 1.5 V。检查饱和、瞬态失真、闭环精度与稳定性，标出交越点和带宽，比较不同电路。模板编号和教材可能不同，按电气角色对照。
3. exp3 先核验已有工程。新建反相器、传输门和二分频器候选与原设计分开。检查反相器、传输门、互补时钟、主从锁存和反相输出反馈，建立独立测试台。用 1.8 V、50 Ω 正弦端口、0 dBm、匹配与独立偏置电源、10 fF 负载。模拟真实前仿，核对输入输出频率、边沿、核心功耗。执行实际版图、DRC、LVS、PEX 后切换至正确提取视图，重复相同条件的后仿。分别找出满足分频和边沿条件的最高稳定输入频率。内置 2.8 GHz 是测试点。不得以开关逻辑或单个频点证明最高频率。匹配电阻功耗与核心分开。按手册记录静态、动态测量条件和定义。

## 4　分频波形与交付

将稳态原始波形按同一时间轴导出为工作区 CSV，表头为 `time_s,vin_v,vout_v,icore_a`，电流可省略。电流以流入核心为正，使用 SI 单位，时间严格递增。调用 `cmos_divider_measure(path=相对工作区的路径,start_s=实际稳态起点,vdd_v=1.8)`。舍去启动过程，建议保留至少 20 个输出周期。工具按阈值线性插值、逐周期检查、计算最大 10% 至 90% 边沿及整数周期的核心平均输入功率。电源须恒定。1% 判据只用于初筛，仍要检查毛刺、相位漂移、丢周期和幅值。edge_resolution_ok 为假时缩小最大仿真步长重跑。按手册确认 T 的含义，注明使用哪个周期。平均功率不得自动当作扣除静态后的动态功耗。

按实验分别写可编辑报告和 PDF，附器件参数、推导、仿真条件、带坐标和标记的波形、指标对照、权衡、误差分析及剩余问题。单列报告索引和原始证据清单，核查图表、单位、路径与引用。未验证项保留“待验证”及下一步，不伪造图或数值。最终只汇报文件位置、关键结果、未满足的要求和不可绕过的环境缺口，不自动对外提交。

### 新建 DFF / 二分频器的自动层次设计（R13）

新建候选仍用 `cmos_design` 或 `/course all`。若 `hierarchy.proof.comparison=EXACT_ORIGINAL_FLAT_GRAPH`，自动派生的 INV/TG/CLKBUF/DFF 层次保持原确认平坦候选的实际器件、尺寸、模型、端子及网的双向一一映射，无需手写网表、排布或再次提交图形 JSON。`hierarchy` 中原生 Xschem 读回 EXACT 不是实际 Virtuoso 或真实性能；未找到 Xschem 为 NOT_RUN。真实 Virtuoso 新工作库若从本轮新候选开始：将设计结果 `files['design.json']` 的父目录传给 `cmos_design_hierarchy_stage_guest`，`expected_flat_sha256` 和 `expected_hierarchy_source_sha256` 分别取 `hierarchy.proof.flat_source_sha256`、`hierarchy.proof.hierarchy_source_sha256`，实际导入及原生回读同前；回读比较用 `cmos_design_hierarchy_compare_spice` 并携带同一双摘要与实际文本。若派生或回读失败，保留原平坦候选并说明缺项，勿冒充已通过。已有真实成功工程依然优先恢复原层次/原网表，不用新模板覆盖。


0.7.10: 模拟课程预筛可显式调用 cmos_course(experiment="exp2",model_card="smic018_tt")，默认仍为典型量级 smic018_typ。记录工艺卡与实际模型结果；不能替代本机 Spectre。

课程新建 EXP2 默认 miller_sizing="extended"，可显式选 standard 保留旧模板。两者不替换原有实验电路。看同一尺寸跨卡结果 model_crosscheck；任何分歧与低过驱动模型敏感性均须实际 PDK 下重新调参、检查全部 MOS 工作区，并按课程原指标量测，不能把模型筛选结果写成实验实测。

### 运放独立测试台（0.7.11）
实验二 manifest 的 `opamp_benches` 提供九个测试台和核心哈希，`fixture_views` 提供开环、闭环层次原理图与独立回读。先使用实际模型和偏置跟随器校准开环，保留未校准闭环的真实结果，再运行单独的直流校准对照；不得用后者覆盖前者。按照测试台 README 导出 CSV，调用 `cmos_opamp_measure`。所有原生 Virtuoso/Spectre/物理验证仍需现场证据。

### EXP1/3 (0.7.12)
`course_benches` 为独立标准SPICE准备文件，保持core哈希；EXP3另含RF无源偏置网络层次视图。实际工艺模型与Cdf映射需本地提供。将实际数据输出为README所列CSV，单端增益/复阻抗用 `cmos_amplifier_measure`，静态和RF时均功耗比较用 `cmos_divider_power_compare`。不自动宣布频率上限、工艺或后仿通过。
