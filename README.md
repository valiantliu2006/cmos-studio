# CMOS Studio 0.7.12

在 ZCode 中更新 `valiantliu2006/cmos-studio` 市场并新开会话。用 `cmos_status` 检查运行中的版本，输入 `/course all` 或让助手读取 `cmos_help(topic="course")` 执行课程任务。详见[课程流程](skills/cmos-studio/references/course.md)。

工作台首页可以输入“设计 1.8 V 共源放大器，负载 5 kΩ，交流增益大于 20 dB”，点击“生成电路图”，再选择“调这张图”。[设计示例和验证范围](skills/cmos-studio/references/design.md)

修正了 MHz 目标单位换算，阻止平坦网表未定义参数进入 SpiceIn 交接。单位反馈运放扫共模范围时保持反馈接入。数字模板只验证理想开关逻辑。没有改变原始课程网表或引入 PDK。

**[中文使用手册：快速连接 Virtuoso、聊天控制、实时调参、常见故障](docs/USER_GUIDE_CN.md)**

CMOS 电路智能设计与调参工具流（ZCode 插件）。在聊天里用自然语言说需求，助手调用本插件的 MCP 工具完成：
**读网表 → 直流 / 小信号 / 交流 / 零极点 / 环路 / 噪声 / 阶跃分析 → 扫描与灵敏度 → 粗扫描 + 迭代调参 → Cadence Spectre 复核 → 可视化面板**。
所有数字来自引擎求解器（牛顿法 + MNA），不由模型编造。

## 安装（ZCode 插件市场）

1. 在 ZCode 插件市场 → 添加 → 添加插件市场，选择本地克隆的仓库目录（根目录含 `marketplace.json`），或填写 `valiantliu2006/cmos-studio`。
2. 核对源码和权限，在个人市场 `cmos-studio-market` 中安装 CMOS Studio。
3. 核对 MCP 实际使用的 Python（需 numpy、scipy、mcp；0.7.x 支持配置解释器；旧宿主可生成兼容包，详见使用手册）。在工作区原有 `config/cadence.local.json` 保留 VMware 普通用户连接配置。
4. 新建任务试用；更新源码后刷新市场源并更新插件，或按 ZCode 支持的方式重新加载会话。已安装插件为源码拷贝，不能只修改仓库而不更新插件。

如果某版本客户端不识别仓库根目录形式的插件源，运行 `python scripts/build_marketplace.py <新的市场目录>`，再添加该目录。生成标准 `marketplace.json + plugins/cmos-studio/` 结构，不会复制本地 config、结果目录或凭据。

## 试用提示

> 用 cmos-studio 分析 examples/two_stage_miller.sp，把相位裕度调到 65° 以上、增益不低于 60 dB，尾电流固定 100 µA，最后用 Spectre 复核并生成面板。

预期：助手依次调用 `cmos_status`、`cmos_describe`、`cmos_analyze`、`cmos_sensitivity`、`cmos_tune_start`（实时后台）、`cmos_tune_control`、`cmos_spectre`、`cmos_panel`，并给出调参前后的指标、器件工作点、Spectre 对照表与面板文件。

## 工具

`cmos_course` `cmos_divider_measure` `cmos_design` `cmos_status` `cmos_help` `cmos_describe` `cmos_analyze` `cmos_sweep` `cmos_sweep2` `cmos_sensitivity` `cmos_optimize` `cmos_loop_reset` `cmos_iterate` `cmos_loop_server` `cmos_spectre` `cmos_calibrate` `cmos_job` `cmos_jobs` `cmos_vm` `cmos_gui_control` `cmos_gui_observe` `cmos_gui_input` `cmos_display` `cmos_tune_start` `cmos_tune_control` `cmos_tune_edit` `cmos_panel`
说明见 `skills/cmos-studio/references/workflow.md`（运行时 `cmos_help(topic)` 返回同一份文件）。亮点：

- **步进设计循环**：`cmos_loop_reset` + 反复 `cmos_iterate`——助手逐步“设数值 → 测试 → 看指标 → 改数值”，每步给出建议与理由，采纳/否决由助手（或用户）决定；
- **旧版步进迭代浮窗**：`cmos_loop_server` 起 localhost 服务，浏览器打开 loop.html 实时显示目标轨迹、当前数值与每步建议；
- **虚拟机画面**：`cmos_vm(action="screenshot")` 把 VM 桌面截屏拉回本地供助手查看，`exec` / `ocean` 命令级操作 Cadence，`view` 生成自动刷新的 vmview.html。

## 目录

```
.zcode-plugin/plugin.json   插件清单
.mcp.json                   MCP 服务器配置（Python 解释器用绝对路径）
server/serve_mcp.py         MCP 服务器（stdio）
scripts/build_marketplace.py  生成标准个人市场目录
cmoslab/                    引擎：netlist mosfet dc mna ac metrics bias topology sweep optimize spectre compare calibrate vmware api panel schematic
process/                    工艺卡（textbook18、textbook05、smic018_typ 内置；smic018_tt.json 由 PDK 校准）
examples/                   示例网表
skills/cmos-studio/         技能卡 + references（工作流、网表语法、指标、目标、Spectre、分析方法、公式、器件、结构）
docs/                       交付文档
tests/                      测试
```

## 配置

- **虚拟机 / Cadence**：`<工作区>/config/cadence.local.json`（已被 .gitignore 忽略），字段：`vmrun`、`vmx`、`user`、`password`、`guest_dir`、`model_lib` 等；查找顺序：环境变量 `CMOSLAB_CONFIG` → `ZCODE_PLUGIN_DATA` → `<工作区>/config/` → 插件目录 `config/`。只用普通账号，只在 `guest_dir` 下读写，不自动关机。
- **Python**：需核对当前 `.mcp.json` 的 `command` 路径（需要 numpy、scipy、mcp）。0.7.x 使用 `python_path`，但需要核对宿主实际展开；旧宿主可生成兼容包。详见中文使用手册。
- **结果目录**：`<工作区>/out/cmoslab/`（可用环境变量 `CMOSLAB_OUT` 改）。

## 命令行（不走聊天时）

```
python -m cmoslab.api status
python -m cmoslab.api analyze examples\two_stage_miller.sp
python -m cmoslab.api optimize examples\two_stage_miller.sp --lock iss --budget 60
```
（在本目录下运行。）

## 已验证 / 未验证

- 已验证：直流 / 小信号 / 交流 / 环路 / 噪声 / 阶跃与 Spectre（引擎一级模型导出）逐项对照 ≤ 1%；SMIC 真实器件（BSIM4）电路级对照见 `references/spectre.md`；回归测试 11 项通过；MCP 握手与全部工具。
- 未验证：在 ZCode 界面里安装后的实际调用（需要用户手动安装后试）；面板（开发中）；回写 Virtuoso（开发中）。

## 原理图生成与验收（0.2.1）

`cmos_panel(source="analysis")` 按网表的真实端口绘图，不再用直流电压决定器件位置。宽版和窄版分别布线；导线不能在异网之间交叉、重叠或穿过器件。若相连端口无法安全画线，使用同名网络标签（不是断路）；实心点只表示同网分支。输出包含布线验收状态。参见 `cmos_help(topic="schematic")`。

本地源码目录运行：
```bash
python -m unittest discover -s tests -v
python -m cmoslab.api analyze examples/two_stage_miller.sp
```
随后在本地助手调用 `cmos_panel(source="analysis")`。若从旧版本升级，刷新插件市场并更新安装；旧 E/G/F/H 快照可能缺失控制端数据，需重新分析。不支持把面板原理图当作 Cadence 原理图/LVS 或版图。

## Virtuoso 实时显示与聊天控制（0.3.0）

在本地 ZCode 聊天输入：

> 打开 Virtuoso 的实时界面，自动检查当前电路并按我的要求完成仿真。

助手调用 `cmos_gui_control(action="start")`，在 ZCode 内置浏览器打开本地实时画面；随后用 `cmos_gui_observe` 获取真实 PNG，按新 frame_id 调用 `cmos_gui_input`，观察、操作、核对循环。支持鼠标点击/双击/拖动/滚动/组合键/文本。预览只读，输入只经 MCP；监听仅 127.0.0.1，停止预览不关闭虚拟机。VMware Linux 客户机需要已登录 X11 和 xdotool + ImageMagick；详见 `cmos_help(topic="virtuoso-gui")`。轮询画面受 vmrun 延迟限制，并非视频流。实际安装后的 ZCode、VMware、Cadence 联调尚需在本机完成。

## 实时调参工作台（0.4.0）

市场名称 **cmos-studio-market**，插件 **CMOS Studio**。完整市场包解压后，选择包含 marketplace.json 的目录添加为个人市场，安装最新版本；无需另外安装 Virtuoso 子插件。安装 Python 依赖：`python -m pip install numpy scipy "mcp==1.29.0"`。在插件配置填写同一个 Python。

聊天发出“自动调参并实时显示工作台，尾电流固定 100 µA，相位裕度 60–85°”，或使用 `/tune`。助手调用 `cmos_tune_start` 并打开 URL。实际求解器每个安全迭代阶段产生事件，工作台每秒更新独立指标轴、参数当前值与最优值、阶段和成本。可直接编辑目标类型、数值、区间、权重、参数范围及固定值。聊天中的修改通过同一版本化接口生效。运行中修改会在安全边界停止旧版本并从新起始值重跑；状态返回当前版本的独立结果路径。工作台和 Virtuoso 预览可在统一显示窗口切换。详见 `cmos_help(topic="tuning")`。

## 默认展开统一显示（0.6.1）

在插件详情配置中启用“默认展开工作台”（默认已开）。确认 ZCode 官方 Browser Use 插件和设置 → 浏览器控制中的内置浏览器控制已开启，并新建任务。发送 `/workbench` 或“打开 CMOS Studio 工作台”，先显示空工作台，不启动虚拟机或计算。启动调参、Virtuoso 或生成报告时会要求助手通过 Browser Use 立即打开/复用同一标签，宿主自动展开右侧面板；标签内切换三种视图。直接 URL/报告文件仍保留。关闭默认展开可手动打开，不影响计算。

ZCode 未公开安装/启用开关直接展开原生窗口的 API；实际展开发生在助手创建浏览器标签时。SessionStart 和 PostToolUse hook 是辅助上下文（Node 在 PATH 时可运行），不启动外部浏览器。详细行为和限制参见 `cmos_help(topic="display")`。

## 0.7.0：逐级原理图预览（只读，不写 Virtuoso）

用 `cmos_layout_plan` 输入原有器件、精确端子网络、外部端口和显式分级
（每级 `id/devices/inputs/outputs`）。返回细线 SVG、同一求解器优化前后
review.html、完整 JSON 端子映射和诊断。多级反馈或远距离线路以真实同名
逻辑网标表示；可用 display_groups 分图。没有 stages 时只返回抽象网标图，
不会自动猜测真实电路。请使用新 output_name，旧预览不覆盖。

`cmos_native_schematic_dry_run` 是**实验性只读**原电路导入准备工具。
提供真实导出 cellview、原 master、原端子/参数/网络和独立记录的源 SHA256，
得到独立工作副本的候选 manifest；不执行 SKILL，不运行 Cadence，不创建
工作副本，不代表 native schCheck、LVS、DRC、PEX 或 Spectre 验证。查看
[输入契约](docs/NATIVE_SCHEMATIC_DRY_RUN_R4.md)和
[实测原理图](docs/STAGE_READABILITY_MEASUREMENTS_20261228.md)。
实际 PDK 版图规划尚未包含在此发布版本。

`.mcp.json` 使用插件已有的 python_path 配置。请保持原来用于 Spectre、
VMware 的 Python 环境。如宿主不能展开该变量，请在本机插件配置保持原
解释器的绝对路径；不要覆盖现有 config/out 或 PDK。云端测试不等于
真实 ZCode 宿主/VM 验证。

如果宿主不支持 `user_config.python_path` 插值，可在源码目录使用
`python scripts/build_marketplace.py NEW_DIRECTORY --python-path "YOUR_PYTHON_EXECUTABLE"`
生成独立的兼容安装包（保留本机原来可用的 Python 可执行文件绝对路径）。
这只修改新包的 MCP command，不改原项目配置。两种配置均通过真实 stdio
MCP 调用的离线验证；并未实际运行 ZCode 宿主。GUI 输入现在要求90秒内、
单次使用的观察帧；若画面或前台窗口改变（包括光标变化），先重新观察，
不要让助手盲目重试。

## 0.7.1：紧凑原理图预览

- 拓扑识别后的放大器、运放与分频电路预览摆位；实线电源端口、网络标签、画布与连线质量审计。详见 [R7 说明](docs/PRESENTATION_R7.md)。
- 只读预览更新，未合入实验鼠标绘线控制器或物理版图路由器；不声称实际 Virtuoso/OA 写入或 PDK 验收。

### MCP 安装兼容性

新版 MCP SDK v2 已改动 FastMCP 接口，本插件当前兼容 v1，新的安装固定已验证的 `mcp==1.29.0`。推荐用独立的 Python 虚拟环境，执行 `python -m pip install -r requirements.txt`，并把该解释器配置为插件的 `python_path`。已有可正常启动的 v1 环境无需更换；不要改动其他插件依赖的环境。若出现 MCP connection closed，先用 `python -c "from importlib.metadata import version; from mcp.server.fastmcp import FastMCP; print(version('mcp'))"` 核对实际配置解释器。参见 [MCP SDK v2 迁移说明](https://py.sdk.modelcontextprotocol.io/v2/migration/#fastmcp-renamed-to-mcpserver)。

## 0.7.2：全新安装修复

锁定已验证的 MCP v1 SDK，防止全新安装自动选中不兼容的 v2；原理图预览和已有电路逻辑保持 0.7.1。

## 0.7.3：并联传输门预览、在线市场更新
- 正确识别互补并联传输门的实际 D/S 连接，根据实际共同端点匹配 PMOS/NMOS；小型锁存器增加真实布线候选。原理图只读。
- 市场根清单使用显式 GitHub 插件源（main），既可通过 GitHub 市场注册，也可直接通过 JSON URL 注册，不依赖本机目录缓存来解析相对路径。打包离线市场仍使用本地相对路径。
- 推荐先在 ZCode 市场源面板刷新 **cmos-studio-market**。原市场若是本地 ZIP 目录，GitHub 推送不会改变该目录。可使用仓库简写 `valiantliu2006/cmos-studio`，或备用原始清单 URL `https://raw.githubusercontent.com/valiantliu2006/cmos-studio/main/marketplace.json`，保留同名市场。不要为刷新而卸载插件或删除数据；更新在新会话中生效。参见 [ZCode 官方插件文档](https://zcode.z.ai/cn/docs/plugin)。
- 真实本地 ZCode 仍需验证市场刷新；原生编辑器鼠标新控制流程尚在独立实验分支。

## 0.7.4：真实电路拓扑优先的原理图表达

专用模板依实际器件、完整端子和网络识别 CS/SF/CG/cascode、Miller 差分与负反馈、互补传输门、反相器链、主从锁存器/分频器；主要信号真实连续连接，短反馈独立走线，允许明确的远程时钟/偏置/电源同名标签。通过图面规范检查方可选用专用模板；未知电路保留明确标记的通用预览。详见 [R9 说明](docs/CONVENTIONAL_SCHEMATICS_R9.md)。它仍是只读原理图预览，不是 Virtuoso 原生生成或已通过 DRC/LVS/PEX 的版图。

## 0.7.5：设计要求→内部确认网表→自动画图
新工具按完整候选网表生成原理图，不再需要调用方填写 stage JSON；复用 Xschem 原生元件库、编辑器和可选真实网表读回，保持端口顺序与每个电气端子。为实际 Cadence 预备原生 SpiceIn 输入文件、完整映射待核表及安全 VM 暂存。实际 Virtuoso 导入及原生电气核验仍须真实环境与 PDK。详见 [R10](docs/NETLIST_FIRST_R10.md)。

## 0.7.6：层次网表与分层显示
支持显式多 `.SUBCKT`、X 调用、作用域和参数绑定；保持真实子单元端口顺序，按实际单元拓扑自动出分图及独立 Xschem 展开读回。层次原网表用于真实 SpiceIn，未知参数只允许参考预览，不进行猜值/导入。详见 [R11](docs/NETLIST_FIRST_R11.md)。

## 0.7.8：真正可编辑的 Xschem 层次电路
保留 0.7.7 的课程自动工作流、选型、调参回填、波形测量。在确认层次网表后复用实际 Xschem Make Symbol 生成子单元及真实原生层次图，并运行独立层次 SPICE 电气回读。原生导入仍优先真实 Virtuoso/SpiceIn、需 PDK 与本机证据。见 [R12](docs/NETLIST_FIRST_R12.md)。

## 0.7.9：从自动设计直接派生可核验层次工程
新建 DFF 和分频器在唯一拓扑识别后自动生成 INV/TG/CLKBUF/主从 DFF 层次，严格证明原候选每个器件、模型、尺寸和端子、每条网络的可逆映射，使用已安装 Xschem 实际生成可编辑层次图。保留原平坦 DUT、调参和课程 /course all；实际 Virtuoso 新工作库暂存需双摘要、真映射、实际原生回读。见 [R13](docs/NETLIST_FIRST_R13.md)。


## 0.7.12：实验一和实验三的独立测试台
- 四种基本放大器生成独立 DC/AC/瞬态测试台以及共源端口阻抗测试，完整保留原 core.sp 和负载；增加 `cmos_amplifier_measure`，依据实测复数电压/电流计算增益及阻抗，可显式去嵌真实并联负载。
- 反相器、传输门、二分频器生成独立逻辑/RF、匹配、RF-idle 和两种 rail-held 静态测试。新增 `cmos_divider_power_compare`，明确区分总开关功耗与相对于指定静态条件的增量，不把单点当最高分频频率。
- 课程 EXP3 增加实际确认的 RF 无源网络、独立偏置/核心电源及可编辑层次图；实际源与电流探针仍由独立 SPICE 或现场原生测试台提供。只在实际原生模型、原理图、版图和提取验证后做验收。
- [使用和 CSV 说明](docs/COURSE_BENCH_R16.md)。

## 0.7.11：独立运放测试台与原生简洁图
- 新增九个独立 SPICE 测试台（偏置、共模、开环 AC/瞬态、未补偿直流偏移的闭环、实际闭环 AC/瞬态、理想参考 AC/瞬态），保持核心网表字节一致。实际工艺模型及开环直流校准必须由现场提供，不伪造仿真。
- 课程实验二同时生成开环与闭环两套层次原理图，保留真实核心及外部激励端口。新增 `cmos_opamp_measure`，从实际导出的 CSV 计算差模增益、带宽、相位裕度估计、瞬态和共模范围，不替代原生环路或签核。
- 各课程候选可生成仅显示动态实例名的原生 Xschem 副本，独立回读核对网表；实际 SVG 边界与文字冲突检查（有 Inkscape 时）。原始工程不改动。参见 [操作说明](docs/OPAMP_BENCH_R15.md)。

## 0.7.10：更严格的模拟筛选

- 新候选可显式使用 model_card=smic018_typ（典型量级）或 smic018_tt（项目已有校准近似）；全过程记录实际模型来源，回填重绘保持同一模型卡。二者均不是本次的真实 PDK/Spectre 结果。
- ICMR 必须从全部器件导通且饱和的有效工作点开始；不再通过排除原本已失饱和的尾管来扩大范围。记录扫法、步长、限制原因。Miller 筛选需要实际单位反馈工作点。
- 自动设计将初始值、优化器最终点及实际扫描/已接受迭代候选进行有界完整复核，按工作点可行性、硬目标达成数量、剩余误差排序，不直接采用快速评分。
- 新建课程 Miller 默认使用扩展尺寸：保留八管连接，开放参考偏置、尾管宽度、偏置镜长度和二级下拉管长度。可用 miller_sizing="standard" 保持旧七参数模板。新模板起点经一级模型搜索，目标本身不变；W 为等效电宽，不直接等于实际 PDK 单指宽度。对同一网表自动使用另一已选工艺卡复核，并明确显示分歧。

- Miller 原生展示增加独立精确回读的简洁副本：隐藏过长原生数值标注，动态显示实例名，原本可编辑图及参数完整保留。
