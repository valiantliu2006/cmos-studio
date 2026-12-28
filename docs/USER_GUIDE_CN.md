# CMOS Studio 使用手册

使用 `/course all` 进入[课程自动流程](../skills/cmos-studio/references/course.md)。启动新会话后先用 `cmos_status` 核实运行版本。单个电路可以在工作台首页直接输入要求。

**适用版本：0.7.10**　｜　**适用环境：Windows 本地 ZCode + VMware Workstation + Linux X11 + Cadence Virtuoso/Spectre**

CMOS Studio 是聊天驱动的模拟电路设计与调参插件。AI 通过 MCP 调用计算引擎及 VMware 通道，工作台负责显示真实截图、迭代过程、约束和分析报告。插件不包含 Cadence 软件、许可证或 PDK。首次配置完成后，日常使用通常只需开启虚拟机、登录桌面，然后在 ZCode 聊天中下达任务。

## 1. 已安装插件、已配置虚拟机：快速开始

如果此前已经能够使用 CMOS Studio 运行 Spectre，**先保留现有配置，不必重装 Python、VMware 或 PDK**。

1. 在 VMware Workstation 中打开运行 Cadence 的虚拟机，使用配置里的普通 Linux 用户登录桌面，解除锁屏。建议先手动打开 Virtuoso，并打开一个测试电路。
2. 在 ZCode 打开此前的本地工作区（须能读取原有的 `config/cadence.local.json`）。确认插件为 0.7.10，已启用官方「浏览器操作」/ Browser Use 及设置中的内置浏览器控制。更新插件或设置后，新开任务。
3. 在聊天中发送下列指令：

> 使用 CMOS Studio，先调用 cmos_status 检查本机环境及 VMware Tools，再调用 cmos_gui_control(action="start") 启动 Virtuoso 实时显示。调用 cmos_gui_observe 获取真实画面。使用官方 Browser Use 打开 CMOS_DISPLAY_OPEN 返回的完整本地 URL，确认右侧工作台已显示 Virtuoso。先只观察，不修改电路。如果某一步失败，请说明是哪一步及错误信息，不要猜测或反复重试。

成功的标志：

- 环境检查显示虚拟机已配置、正在运行、VMware Tools 可用。
- `cmos_gui_observe` 返回 PNG 图像和 `frame_id`，能看到当前桌面。
- 工作台的 Virtuoso 标签显示当前虚拟机画面，状态会更新。默认截图间隔 3 秒，实际速度受 VMware 通道限制。
- 只完成前两项而右栏未打开，说明连接可能已经成功，问题在展示环节，见第 4 节。不要重新配置已正常的 VMware。

## 2. 首次安装与连接环境

### 2.1 检查 ZCode 插件及 Python

在 ZCode 插件市场中添加 GitHub 仓库 `valiantliu2006/cmos-studio`，进入个人市场 `cmos-studio-market`，安装或更新 CMOS Studio。使用市场源的单独刷新功能获取新版。本地 ZIP 市场不能自动同步 GitHub，须更新本地文件。

安装后确认：

- CMOS Studio 处于启用状态，MCP 服务器 `cmos-studio` 已加载。
- 官方「浏览器操作」/ Browser Use 插件处于启用状态；设置 → 浏览器控制 → 启用内置浏览器控制。
- CMOS Studio 配置项「默认展开工作台」（`auto_expand`）开启。
- 在本地 Windows 工作区打开新任务，避免旧会话仍使用旧 MCP 进程。必要时发送 `/reload`。

**当前版本的 Python 路径要特别注意：** 0.7.x 默认使用配置的 `python_path`；原 0.6.1 使用固定本机 Anaconda 路径。核对 ZCode 的 MCP 服务器详情所用解释器可运行 numpy、scipy、mcp。若宿主不支持此变量，执行 `python scripts/build_marketplace.py NEW_DIRECTORY --python-path "ABSOLUTE_PYTHON_EXECUTABLE"` 得到新的兼容市场目录，使用原来可用的解释器。不要覆盖旧目录或新增第二个同名 MCP 服务器。

在 Windows PowerShell 中检查本机 Python：

```powershell
python -c "import sys; print(sys.executable)"
```

将查到的路径代入以下命令。请使用 **MCP 实际启动的同一个解释器** 安装依赖：

```powershell
$py = 'C:\Path\To\Your\python.exe'
Test-Path $py
& $py -m pip install numpy scipy "mcp==1.29.0"
& $py -c "import numpy, scipy; from importlib.metadata import version; from mcp.server.fastmcp import FastMCP; print('CMOS Studio Python OK',version('mcp'))"
```

路径只是示例，必须替换为自己的真实路径。已有依赖且检查成功时不需重装。MCP v2 与当前 FastMCP v1 接口不兼容；新安装固定 mcp==1.29.0。若共享解释器有其他插件依赖 v2，请创建 CMOS Studio 专用 venv 并配置 python_path，不要将共享解释器降级。Node 在 PATH 上时，辅助 Hook 可提供自动打开工作台的上下文；Node 不可用时，MCP、技能和命令仍可正常工作，浏览器操作本身须由 ZCode 执行。

### 2.2 检查 Windows 与 VMware

在 Windows PowerShell 中确认 `vmrun.exe` 存在。下面是 VMware Workstation 的常见安装路径，若你的安装目录不同，需要改成实际值：

```powershell
$vmrun = 'C:\Program Files (x86)\VMware\VMware Workstation\vmrun.exe'
Test-Path $vmrun
& $vmrun -T ws list
```

运行列表应包含 Cadence 虚拟机的 `.vmx` 路径。若未开机，则在 VMware 中先手动开机并登录桌面。可使用：

```powershell
$vmx = 'D:\CadenceVM\Linux\Linux.vmx'
& $vmrun -T ws checkToolsState $vmx
```

使用真实 `.vmx` 文件路径，不是 `.vmdk`、快捷方式或 ISO。应确保 VMware Tools / open-vm-tools 正常，允许 guest 操作。GUI 实时显示不需要额外 VNC、SSH 或开放公网端口。

### 2.3 检查 Linux 虚拟机

**在已经登录的 Linux 图形桌面打开终端**，用你的普通用户执行：

```bash
id -un
echo "$XDG_SESSION_TYPE"
echo "$DISPLAY"
printf '%s\n' "${XAUTHORITY:-}"
command -v xdotool
command -v import
xdotool getdisplaygeometry
command -v virtuoso
command -v spectre
mkdir -p "$HOME/lab/cmoslab"
```

检查结果：

| 项目 | 正常情况 / 处理方法 |
| --- | --- |
| 用户 | 与连接配置的 user 相同，不使用 root |
| 图形会话 | 使用 X11/Xorg；Wayland 原生桌面当前不支持。必要时注销后选择 Xorg 登录 |
| DISPLAY | 例如 `:0` 或 `:1`，以实际输出为准 |
| XAUTHORITY | 可能为空；若非空且是当前用户可读文件，可作为配置；不要读其他用户或登录管理器的认证文件 |
| xdotool | 必须能够执行，并能返回桌面宽高 |
| 截图工具 | 有 ImageMagick 的 `import`，或同时有 `xwd` 和 `convert` |
| Virtuoso / Spectre | 已安装且许可正常；若命令找不到，需先加载真实 Cadence 环境脚本 |
| 工作目录 | 普通用户可写，用于临时截图、仿真输入和输出 |

缺少工具时由本机管理员依据 Linux 发行版安装。例如 Debian/Ubuntu 可在得到授权后使用 `sudo apt install xdotool imagemagick`。RHEL 系发行版请使用其适用的软件源与包管理器。无需让 AI 取得 root 密码。不要通过 `xhost +` 关闭访问控制。

### 2.4 创建连接配置（只需一次）

在你**当前 ZCode 工作区**中创建 `config/cadence.local.json`。如果已有可用配置，只补充 `gui_display` 或 `gui_xauthority` 等缺失字段，不要覆盖原来的 PDK 与环境配置。

以下为可编辑示例，所有路径、用户名和密码占位符均应替换为本机真实值。为了先测试窗口连接，`env` 可为空；若要运行 Spectre/OCEAN，设置为实际设置好工具及许可证环境的 shell 语句。

```json
{
  "vmrun": "C:\\Program Files (x86)\\VMware\\VMware Workstation\\vmrun.exe",
  "vmx": "D:\\CadenceVM\\Linux\\Linux.vmx",
  "user": "YOUR_LINUX_USER",
  "password": "YOUR_LOCAL_VM_PASSWORD",
  "guest_dir": "/home/YOUR_LINUX_USER/lab/cmoslab",
  "gui_display": ":0",
  "gui_xauthority": null,
  "env": "",
  "timeout": 900
}
```

字段说明：

| 字段 | 用途 |
| --- | --- |
| vmrun | Windows 上 VMware 通道的可执行文件 |
| vmx | 本机 Cadence VM 的准确配置文件 |
| user / password | 已登录的 Linux 普通用户及其本地密码 |
| guest_dir | Linux 用户拥有的专用工作目录 |
| gui_display | 第 2.3 节实际 `echo "$DISPLAY"` 的值 |
| gui_xauthority | 默认 null 自动使用该用户自身图形会话；需要时填真实绝对路径 |
| env | 运行 guest 脚本前加载的实际 Cadence 环境命令，例如已有脚本的 `. /实际路径/bashrc` |

Spectre 的可选工艺字段（仅当你实际使用对应 PDK 时配置）：

- `model_lib`：虚拟机内真实 Spectre 模型库路径。
- `model_sections`：模型库所需的 section 名称，按 PDK 说明设置。
- `nmos` / `pmos`：实际 NMOS / PMOS 模型名；当前内置 SMIC 0.18 µm 适配默认 n18 / p18。
- `vdd`、`lmin`：工艺对应电源及最小沟道长度。不要把其他工艺的配置冒充 SMIC。

连接配置查找优先级：`CMOSLAB_CONFIG` 指定的文件 → 若提供 `ZCODE_PLUGIN_DATA` 则对应插件数据目录 → 当前工作区的 `config/cadence.local.json` → 插件根目录的 `config/cadence.local.json`。通常只需使用工作区文件；如果 cmos_status 读到的路径与预期不同，检查高优先级旧配置。

**安全提醒：** 密码只在本机配置文件中填写。不要在聊天、截图、GitHub、README 或日志中粘贴真实凭据；不要提交该 JSON。仓库已忽略 `config/cadence.local.json`，但其他工作区仍需要确认自己的忽略规则。不要公开工作台 URL（其中包含会话令牌），不要把本地服务转发到公网。

### 2.5 分层验收

在 ZCode 聊天依次要求执行：

1. `cmos_status()`：确认工艺卡、示例网表、虚拟机配置路径和 VMware Tools。
2. `cmos_vm(action="status")`：确认正确的虚拟机正在运行。如果未开机，由用户启动；也可在明确请求下调用 `cmos_vm(action="start")`，这只无界面启动 VM，仍需登录图形桌面。
3. `cmos_gui_control(action="start")`：启动 GUI 截图服务。默认每 3 秒更新。
4. `cmos_gui_observe()`：检查能否收到真实 PNG 及 frame_id。
5. `cmos_display(action="open", view="virtuoso")`：打开统一显示工作台；用 ZCode Browser Use 打开返回的完整 URL。

只有第 5 步成功不是连接证明：空工作台也能打开；必须看到第 4 步的真实画面。

## 3. 日常操作：聊天指令

你可以自然语言操作，不需要手写 Python。斜杠命令须在 ZCode 输入框的命令菜单中选中并发送；找不到时直接发送对应自然语言。

| 用户想做什么 | 建议输入 |
| --- | --- |
| 打开工作台 | `/workbench`；仅打开显示窗口，不启动 VM 或仿真 |
| 连接当前 Virtuoso | `/virtuoso` 后补充「连接当前已打开的 Virtuoso，并显示实时画面；只观察」 |
| 开始调参 | `/tune` 后补充电路网表、目标、范围、固定值 |
| 检查当前界面 | 「观察当前 Virtuoso 原理图，列出能确认的器件及连接；不要修改」 |
| 打开已有 cell | 「在 Library Manager 找到 [库]/[cell]/schematic，以只读方式打开，确认名称」 |
| 调整器件 | 「在测试副本里把 M6 的 W 改为 180 µm，L 不动，检查属性；先不要保存」 |
| 运行仿真 | 「在当前 ADE 中检查仿真设置与变量，按现有配置运行，读取结果；不要覆盖其他设计」 |
| 暂停调参 | 「暂停当前自动调参，保留已得到的结果」 |
| 停止显示 | 「停止 Virtuoso 实时预览，但保留 Virtuoso 和 VM 运行」 |
| 保存修改 | 「经我确认，把当前所述修改保存到 [明确的测试 cell/view]，不要覆盖原设计」 |

以上操作均取决于当前实际 GUI、所用模型的视觉能力及用户授权。打开已存在设计、修改属性、调用 ADE 等由 AI 根据截图逐步执行，不是预先固定坐标的宏。

### 3.1 Virtuoso 控制机制

- `cmos_gui_observe()` 观察当前桌面，返回真实图像和一次性 `frame_id`。
- `cmos_gui_input(frame_id=..., action=...)` 执行一个鼠标/键盘动作，之后返回新的截图。支持 move、click、double_click、drag、scroll、key、text。
- 坐标必须根据当前原始 PNG 确定，不能直接复制示例坐标；按键示例 `Escape`、`Return`、`ctrl+s`。文本目前支持可打印 ASCII 字符，回车单独发送。
- 看到错误弹窗、前台窗口改变、操作不确定或输入失败时，先重新观察，不要盲目重试。请不要在 AI 点击过程中同时手动切换同一台 VM 的前台窗口。
- **0.7.x 仅允许90秒内、单次使用的观察帧。** 输入前重新捕获并核对旧帧摘要、前台窗口与显示几何；窗口/画面变化（包括光标闪烁）时须重新观察，不要盲目重试。离线守卫测试已通过，真实 X11 窗口竞态仍无法彻底排除。

浏览器中的 Virtuoso 截图是只读的，不能直接在截图上输入来控制 VM。用户本人需要操作时，在 VMware 窗口完成；AI 则通过 MCP 表达鼠标键盘输入。若有需要，可以在工作台切换显示尺寸而不影响 GUI 坐标计算。

## 4. 实时工作台及窗口未自动展开的处理

统一工作台包含首页、Virtuoso、调参、分析报告四个视图。启动显示窗口本身不会自动启动 VM 或仿真；实际有会话时才显示对应内容。

### 4.1 默认自动展开

启动 GUI/调参/报告成功时，默认会返回类似：

```text
CMOS_DISPLAY_OPEN: http://127.0.0.1:<随机端口>/s/<会话令牌>/#virtuoso
```

这只是格式示例，不能直接访问。必须使用你当前 ZCode 助手真实返回的完整 URL。助手需要用官方 Browser Use 新建或复用标签、确认实际页面可见。ZCode 文档说明新建标签页时会展开右侧面板；但插件启用开关没有公开的直接展开原生侧栏接口。

### 4.2 你遇到“使用命令后窗口没有弹出来”时

1. 输入下面的精确测试指令：

> 调用 cmos_display(action="open", view="auto")，获取 CMOS_DISPLAY_OPEN 完整 URL。使用官方 Browser Use **新建 ZCode 内置浏览器标签页** 打开它，不要只返回链接，不要打开外部 Chrome/Edge。确认页面标题和内容。失败时明确报告是 MCP 调用失败还是 Browser Use 调用失败。

2. 如果助手返回了 URL 却没有打开右栏：点击 ZCode 右上角侧栏按钮，添加「浏览器」标签，把真实 URL 粘贴到地址栏。这样可绕过自动展开问题继续使用。确保当前任务在前台。
3. 如果手动打开也失败：在同一会话重新调用 `cmos_display(open)`，因为端口和令牌是针对当前 MCP 进程的；旧会话退出、重启或 /reload 后，旧 URL 可能失效。如果 ZCode 运行于 SSH/WSL/远程环境，localhost 所在机器可能不同，建议先在本机 Windows 工作区验证，当前版未承诺远程工作区可直接访问。
4. 如果只显示首页或“等待 Virtuoso”：显示已连接，但 GUI 服务尚未启动，继续调用 `cmos_gui_control(action="start")` 和 `cmos_gui_observe()`。
5. 如果找不到 cmos_display：确认 0.7.10 已安装、MCP 连接正常、新会话已加载该工具；如果 Browser Use 找不到，检查官方插件开关、内置浏览器控制及工具搜索设置。

退出浏览器标签不等于结束优化或 VM。要关闭统一展示服务而保留任务，用 `cmos_display(action="close")`；再次打开用 `/workbench`。要停止 GUI 轮询，用 `cmos_gui_control(action="stop")`。要停止调参则用 `cmos_tune_control(action="stop")`。这些工具不会关闭虚拟机。

## 5. 自动调参：推荐完整工作流

### 5.1 第一遍：内置示例，无需 Virtuoso

先使用插件自带的 `examples/two_stage_miller.sp` 试用。该网表采用 textbook18 教学模型，原有目标包括增益、GBW、PM 和功耗。它是测试示例，不代表真实 PDK 电路。

在聊天中发送：

> 用 CMOS Studio 分析 examples/two_stage_miller.sp，尾电流 iss 固定 100 µA，增益 ≥ 60 dB，GBW ≥ 10 MHz，相位裕度区间为 60–85°，功耗 ≤ 2 mW。先检查可调参数及范围，然后启动实时自动调参；打开统一工作台的调参视图。报告每项指标的真实最新值、可行最优值、优化是否达标以及最后的结果文件。不要修改 Virtuoso 原有电路。

助手应依次完成：

`cmos_describe` → `cmos_analyze`（基线） → 必要时 `cmos_sensitivity`/ `cmos_sweep` → `cmos_tune_start` → `cmos_tune_control(status)` → `cmos_panel(source=该版本结果文件)`。

如想先查看设置再开始，可要求 `cmos_tune_start(run=false)`，在界面中点「运行」。实际工具参数示例：

```json
{
  "path": "examples/two_stage_miller.sp",
  "goals": {
    "gain_db": {"op": "min", "value": 60},
    "pm_deg": {"op": "range", "lo": 60, "hi": 85},
    "gbw_hz": {"op": "min", "value": 10000000},
    "power_mw": {"op": "max", "value": 2}
  },
  "values": {"iss": "100u"},
  "locked": ["iss"],
  "bounds": {"cc": [2e-13, 5e-12]},
  "run": false
}
```

此处 cc 范围与内置网表一致。其他项目先读网表，再配置合法的参数范围。实际有无可行解由求解器决定，不能预先保证指标全部达成。

### 5.2 真实项目：准备网表

1. 使用 Virtuoso/ADE 的实际导出功能或项目已有文件，取得可供引擎解析的网表；必要时根据已知真实连接整理成其支持的 SPICE 格式。
2. 在聊天中给出本地文件路径，如果使用自定义网表，要求 AI 先核对 MOS 的 D/G/S/B 端口、电源、输入/输出、反馈及工艺卡。
3. 用 `cmos_describe` 确认可调参数；参数须由网表中 `tune` 声明。举例：

```spice
.param cc=1p tune min=0.2p max=5p unit=F
.param iss=100u tune min=20u max=400u unit=A
```

4. 明确约束和优先级、指定固定值，随后按示例流程启动调参。

当前版不保证直接从任意 Virtuoso cell 自动提取完整合法网表，也没有注册 `cmos_writeback` 一键回写工具。若要从正在打开的电路开始，先让 AI 通过 GUI 核对并导出实际网表；不能只凭截图猜连接。对于复杂 PDK 子电路、受控源及不支持的模型，先检查转换限制。

### 5.3 看懂参数及曲线

| 区域 | 含义 |
| --- | --- |
| 内部迭代过程 | 标称点 → 粗扫描/偏置自愈 → 筛选起点 → LM 局部优化 → 完整验证 |
| 关注指标 | 各指标当前值、目标及可行最优值；各自独立坐标轴，绿色区间/阈值为目标 |
| 参数迭代 | 选择参数查看轨迹；表格显示设定值、最近测量、可行最优、范围或固定值 |
| 最近迭代 | 扫描、接受或拒绝的试探、可行性、目标函数 F；F 越小通常表示残差较低，不代表所有指标已达标 |
| 目标与参数设置 | 编辑目标方向、数值、闭区间、权重及参数上下界、锁定状态 |
| 配置版本 | rN 代表当前配置版本；修改者和修改记录可见；只评价当前版本的测量 |

常用单位：

- 增益 `gain_db`（dB）；相位裕度 `pm_deg`（度）。
- `gbw_hz` 使用 Hz；`gbw_mhz` 使用 MHz。
- `power_mw` 使用 mW。
- SPICE 参数后缀：`u` 为 10^-6、`p` 为 10^-12、`k` 为 10^3、`meg` 为 10^6（注意 `m` 是毫，不是兆）。

### 5.4 修改目标、固定值与暂停

界面与 AI 操作使用同一份版本配置。例：在聊天中发送：

> 把当前相位裕度目标改为 65–80°，增益仍 ≥ 60 dB，其余目标保持不变。将补偿电容允许范围改为 0.5–3 pF，并将其起始值设为 1 pF；iss 固定 100 µA 不变。继续实时调参。

AI 先读取当前 revision，再调用 `cmos_tune_edit(revision=实际版本, goals=..., parameters=...)`。也可以在网页中编辑并点击「应用修改」。锁定参数不参与优化；非 tune 参数不可解锁。当前设定值必须位于允许范围内。运行中保存配置后，旧计算在安全边界退出，**按新配置起始值重新开始**，并非自动从旧最优续跑。若希望从上一轮最优继续，明确要求将其合法参数填入新起始值，仍保留固定约束。

用户和 AI 同时编辑时若版本冲突，先读取最新配置、核对差异，再保存；不要覆盖他人刚做的修改。暂停只停止下一轮计算，不会强制杀死正在运行的分析。最终确认全部目标状态与实际可行性。

## 6. Spectre 复核和原理图检查

### 6.1 Spectre

内置求解器用于快速分析与设计探索，最终电路准确性要以配置正确的 PDK/Spectre 仿真为准。优化完成后，要求 AI 将**同一份网表及该版本的最终参数**传给 Spectre 复核，不能只用网表初始值。

> 读取本次优化最终结果文件中的实际参数，按完全相同的网表与参数调用 cmos_spectre，对比 DC、AC、环路稳定性等结果，说明哪些指标尚未达标，不修改原电路。

- `models="level1"`：用引擎一级模型导出，主要检查数值计算方法。
- `models="smic"`：当前内置的 SMIC 适配，须实际具备对应 PDK、模型库路径、section、模型名与许可证。
- `models="auto"`：按工艺卡选择；不能将 textbook 教学模型结果当作真实 PDK 结果。
- `wait=false` 时由 `cmos_job(job_id=...)` 获取后台结果。
- 模型、拓扑、工作点和分析条件都要核对。当前 Spectre 转换有明确元件及 PDK 限制，详见 `cmos_help(topic="spectre")`。

### 6.2 电路图和报告

要求：

> 从这次调参结果 JSON 生成分析报告及电路图，指定 source 为该结果的真实路径，检查宽版与窄版异网交叉为零以及器件端口完整。显示于统一工作台的分析报告视图。

`cmos_panel` 根据解析后的真实网表生成报告、曲线和原理图；若无法无交叉直连，使用完全相同的网络标签表达连接。不得为美观删线或改变网络。报告生成失败或出现布线验收警告时，应重新检查原始连接。该图不是 Cadence 原生 schematic、版图或 LVS 验证结果。

若要把最终尺寸修改至 Virtuoso 的实际电路，先由 AI 列出参数修改表，你确认后在**明确的设计副本**中通过受控 GUI 操作修改；再在实际 ADE 中重新核对与仿真。当前版没有通用自动创建/保存 cellview 的一键回写工具。

输出通常位于工作区 `out/cmoslab/`（若设置 `CMOSLAB_OUT`，则以实际目录为准）：

- `analysis.json`：基线分析结果。
- `optimize_live_<会话ID>_r<版本>.json`：自动调参保存的结果。
- `analysis_live_<会话ID>_r<版本>.json`：所有 tune 变量锁定时的分析结果。
- `spec_*.scs` 等：Spectre 导出与复核文件。
- `cmos-panel.html`、`cmos-panel-page.html`：面板片段与独立页面。

最终以工具返回的实际完整路径为准。关闭 MCP 会话后，实时事件和未保存表单不保证保留；已落盘的结果文件仍在工作区。

## 7. 常见问题速查

| 现象 | 首先检查 |
| --- | --- |
| 找不到新版本 | 市场源是否 GitHub；单独刷新个人市场；本地 ZIP 源不会随远程更新 |
| MCP 工具缺失 / 连接关闭 | 0.7.x 实际 .mcp.json Python 路径、numpy/scipy/mcp、插件是否启用；新会话或 /reload |
| VM 未配置 | 配置文件所在工作区与实际读取路径、JSON 语法、普通用户、密码是否已在本机配置 |
| VM 未运行 / Tools 不可用 | vmrun list、checkToolsState、准确 .vmx 路径；手动开机并登录 |
| X11_UNAVAILABLE | 登录 Xorg 桌面、解除锁屏，检查 DISPLAY/XAUTHORITY；不可使用 root 或放宽所有 X11 权限 |
| MISSING_XDOTOOL / MISSING_CAPTURE | 客户机安装所需工具后再启动 |
| GUI 截图正常但没有 Virtuoso | 在同一个 X11 桌面实际启动 Virtuoso 并打开正确 cell |
| 截图过大 / 卡顿 | 降低 VM 分辨率、增加截图间隔（2–30秒），不要把截图轮询当视频流 |
| 有 URL 却没有右栏 | 第 4 节：确认官方 Browser Use，必要时新建浏览器标签并手动打开真实 URL |
| 打开 URL 显示连接断开 | 当前 MCP 生命周期、旧 URL/端口、是否在本机工作区；重新获取 URL |
| 指标始终未达标 | 检查是否有可行工作点、目标是否冲突、范围和固定值是否限制可行域；不要未经同意放宽目标 |
| Spectre 找不到模型或许可证 | 检查真实 PDK include、section、器件模型名、env 及许可证；与 GUI 通道分开排查 |
| 画图或报告不正确 | 指定同一版本结果 JSON；重新核对实际网表及端口数据，不手工猜测 |

## 8. 一次完整任务模板（直接发送给本地 ZCode）

> 1. 先检查 CMOS Studio、VMware Tools、图形会话，并连接已打开的 Virtuoso，保持实时画面。
> 2. 使用我提供的网表 [文件路径]，核对拓扑、工作点、可调变量，不猜测连接。
> 3. 初始值 [填写]，可调范围 [填写]，固定值 [填写]，目标 [填写增益/GBW/PM/功耗等]。先确认我的约束。
> 4. 启动实时调参并打开工作台；显示各指标及参数轨迹、迭代阶段和可行性。允许在约束内自主优化，不擅自修改硬约束。
> 5. 结束后保留该版本最终 JSON；使用相同参数和真实 PDK 进行 Spectre 复核并生成原理图和报告。
> 6. 只报告可验证的结果及未达标的指标；未获授权不得改动或覆盖原 Virtuoso 设计。需要实际修改时先列出修改表供我确认。

## 9. 版本边界与参考资料

0.7.x 仅集成经过离线验证的逐级原理图预览与实验性只读 native manifest，不写 Virtuoso。确认新工具 `cmos_layout_plan` 能读取真实网表的显式 stages，并打开生成的 review.html；`cmos_native_schematic_dry_run` 只保存候选 manifest，不创建 cellview。旧 GUI 回归已在离线环境通过。实际 ZCode/VMware/Cadence 端到端连接和自动展开仍须本机验收，原工具的手动操作仍适用。详细新功能见 README 及 native 输入契约。

### 0.7.1 预览新增

原 `cmos_layout_plan` 入口不变：自动评估紧凑拓扑候选；查看结果中的 wired_boundary_ports、wired_rail_ports、rail_ports、canvas_area_px2 和真实逻辑线长度，使用 review.html 对比原方案。原理图同名真实标签允许分组，实际 Virtuoso 连接、原生网表、仿真仍需实机核验。

### 市场不显示更新

先在 ZCode 市场源面板刷新 cmos-studio-market；检查源是否为 GitHub repo 而非本地 ZIP 路径。0.7.10 根目录市场清单指定实际在线 GitHub 源，支持 GitHub 仓库简写 valiantliu2006/cmos-studio，也支持原始 JSON URL https://raw.githubusercontent.com/valiantliu2006/cmos-studio/main/marketplace.json。保持同名市场，不要卸载清空插件数据来刷新。新版本安装后新开会话。

## 从设计需求直接自动绘制原理图
参见 [R10 网表先行工作流](NETLIST_FIRST_R10.md)。新功能先冻结电气网表，再生成真实可编辑 Xschem 原理图，若本机有 Xschem 自动读回核对。实际 Virtuoso 请使用成熟原生 SpiceIn 导入器；准备文件和VM暂存不代表原生导入成功。
