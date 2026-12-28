# cmos-studio

**[中文使用手册：快速连接 Virtuoso、聊天控制、实时调参、常见故障](docs/USER_GUIDE_CN.md)**

CMOS 电路智能设计与调参工具流（ZCode 插件）。在聊天里用自然语言说需求，助手调用本插件的 MCP 工具完成：
**读网表 → 直流 / 小信号 / 交流 / 零极点 / 环路 / 噪声 / 阶跃分析 → 扫描与灵敏度 → 粗扫描 + 迭代调参 → Cadence Spectre 复核 → 可视化面板**。
所有数字来自引擎求解器（牛顿法 + MNA），不由模型编造。

## 安装（ZCode 插件市场）

1. 在 ZCode 插件市场 → 添加 → 添加插件市场，选择本地克隆的仓库目录（根目录含 `marketplace.json`），或在版本合并发布后填写 `valiantliu2006/cmos-studio`。
2. 核对源码和权限，在个人市场 `cmos-studio-market` 中安装 CMOS Studio。
3. 核对 MCP 实际使用的 Python（需 numpy、scipy、mcp；0.6.1 的 .mcp.json 使用固定路径，详见使用手册）。在工作区原有 `config/cadence.local.json` 保留 VMware 普通用户连接配置。
4. 新建任务试用；更新源码后刷新市场源并更新插件，或按 ZCode 支持的方式重新加载会话。已安装插件为源码拷贝，不能只修改仓库而不更新插件。

如果某版本客户端不识别仓库根目录形式的插件源，运行 `python scripts/build_marketplace.py <新的市场目录>`，再添加该目录。生成标准 `marketplace.json + plugins/cmos-studio/` 结构，不会复制本地 config、结果目录或凭据。

## 试用提示

> 用 cmos-studio 分析 examples/two_stage_miller.sp，把相位裕度调到 65° 以上、增益不低于 60 dB，尾电流固定 100 µA，最后用 Spectre 复核并生成面板。

预期：助手依次调用 `cmos_status`、`cmos_describe`、`cmos_analyze`、`cmos_sensitivity`、`cmos_tune_start`（实时后台）、`cmos_tune_control`、`cmos_spectre`、`cmos_panel`，并给出调参前后的指标、器件工作点、Spectre 对照表与面板文件。

## 工具

`cmos_status` `cmos_help` `cmos_describe` `cmos_analyze` `cmos_sweep` `cmos_sweep2` `cmos_sensitivity` `cmos_optimize` `cmos_loop_reset` `cmos_iterate` `cmos_loop_server` `cmos_spectre` `cmos_calibrate` `cmos_job` `cmos_jobs` `cmos_vm` `cmos_gui_control` `cmos_gui_observe` `cmos_gui_input` `cmos_display` `cmos_tune_start` `cmos_tune_control` `cmos_tune_edit` `cmos_panel`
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
- **Python**：需核对当前 `.mcp.json` 的 `command` 路径（需要 numpy、scipy、mcp）。本开发分支改为 `${user_config.python_path}`（需验证目标 ZCode 的配置插值）；原 0.6.1 包仍为维护者本机固定路径。详见中文使用手册。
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

### Experimental automatic layout preview (feature branch)

`cmos_layout_plan` draws stage-aware schematics. The separate
`cmos_physical_plan_preview` and `cmos_auto_physical_preview` tools are
experimental **abstract metal previews**, not native Virtuoso Layout
generators. The automated version needs exact caller-selected master
geometry, pin access, orientation and technology rules, but not device
coordinates. See [automatic placement](docs/PHYSICAL_AUTO_R3.md) and
[measured synthetic results](docs/PHYSICAL_AUTO_MEASUREMENTS_20261228.md).
No DRC/LVS/PEX has been run, and it never writes an actual CAD cell.

### MCP 安装兼容性

新版 MCP SDK v2 已改动 FastMCP 接口，本插件当前兼容 v1，新的安装固定已验证的 `mcp==1.29.0`。推荐用独立的 Python 虚拟环境，执行 `python -m pip install -r requirements.txt`，并把该解释器配置为插件的 `python_path`。已有可正常启动的 v1 环境无需更换；不要改动其他插件依赖的环境。若出现 MCP connection closed，先用 `python -c "from importlib.metadata import version; from mcp.server.fastmcp import FastMCP; print(version('mcp'))"` 核对实际配置解释器。参见 [MCP SDK v2 迁移说明](https://py.sdk.modelcontextprotocol.io/v2/migration/#fastmcp-renamed-to-mcpserver)。
