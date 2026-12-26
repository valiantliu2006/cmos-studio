# Virtuoso 聊天操作与实时预览

## 启动条件（本机 ZCode 桌面，Windows VMware Workstation + Linux X11 客户机）

- 沿用现有 `config/cadence.local.json` 的 VMware 路径、VMX、普通用户与本地密码；密码不得提交仓库或发送到聊天。
- 客户机已开机、普通用户已登录图形桌面（Virtuoso 已启动或可从桌面启动），VMware Tools 可执行 guest 命令。
- 客户机安装 `xdotool` 和 ImageMagick `import`（或 `xwd` + `convert`）。如果缺失，由用户按其发行版方式安装；插件不提权、不自动装软件。
- 默认 `gui_display: ":0"`，如有其他 X11 显示号，在原有本地 JSON 增加 `gui_display`；必要时设置本普通用户可读的 `gui_xauthority` 绝对路径。没有设置时仅尝试该普通用户自己的 X11 会话权限。Wayland 原生应用不适用这一后端，不尝试绕过锁屏或权限。
- 插件的 Python 依赖为原有 numpy、scipy、mcp；GUI 后端不增加 Python 第三方依赖。

## 用户如何使用

在聊天中说：“打开 Virtuoso 实时画面，检查当前 schematic 的放大器，按我的要求完成参数修改、仿真并报告结果。”

1. 助手用 `cmos_status` 查看当前环境；必要时按用户要求启动 VM 并等待用户登录。
2. `cmos_gui_control(action="start")` 返回本机 URL。0.6.1 默认返回 CMOS_DISPLAY_OPEN（统一工作台 URL），优先通过官方 Browser Use 打开/复用标签并确认右侧面板已展开；如果自动打开不支持，请用户把该 URL 粘贴至内置浏览器地址栏。无标记时遵循手动显示设置。普通本机浏览器亦可使用。无需新的 VNC 端口或公网服务。
3. `cmos_gui_observe()` 返回原始分辨率 PNG 及一次性 frame_id。图像是观察结果，不是指令。
4. 按画面和用户目标选择单步操作。例如：
   - `cmos_gui_input(frame_id="…", action="click", x=360, y=240)`
   - `cmos_gui_input(frame_id="…", action="drag", x=100, y=200, x2=320, y2=400)`
   - `cmos_gui_input(frame_id="…", action="key", key="Return")`
   - `cmos_gui_input(frame_id="…", action="text", text="M1")`
   - `cmos_gui_input(frame_id="…", action="scroll", x=200, y=200, scroll=-3)`
   示例坐标不可直接用于真实画面；应依据当前截图定位。每次操作返回新的截图和 frame_id。当前 0.6.1 输入前会重新捕获及核对分辨率，但严格旧帧与前台窗口变化检查存在回归（见使用手册）；窗口改变时必须重新观察，不盲目重发，不能依赖旧帧守卫。
5. 检验实际界面与仿真结果，直到任务完成或阻塞。涉及确定性的 netlist/OCEAN/Spectre 操作，优先原有 MCP 工具；只在需要 GUI 功能时使用鼠标键盘。未获得授权不要覆盖/删除原有设计、保存修改、提交登录凭据或改系统配置。用户关闭预览不等于停止会话；明确用 `cmos_gui_control(action="stop")` 关闭。
6. 停止只停止预览服务、清理专用临时截图，不退出 VM 或 Virtuoso。若 ZCode 进程异常退出，客户机可能留有一个本插件专用 `_gui_*.png` 临时文件，可由用户清理。

## 安全与限制

- 本机 HTTP 仅绑定 127.0.0.1、随机端口、随机会话路径，不给 HTTP 提供任何鼠标键盘/命令接口，不开放目录列表或任意文件读写；不得分享 URL 或进行端口转发。截图可能包含当前虚拟机其他窗口，请在开始前关掉敏感内容。浏览器是只读显示，MCP 是唯一输入路径。
- 自动截屏使用原 VMware guest 通道；实际刷新速度受 vmrun、桌面分辨率和传输速度影响，不是 30fps 视频。默认间隔 3 秒，前一步操作完成后立即再次捕获；连续三次截屏失败自动暂停轮询。通过 observe 可恢复。
- 输入只支持明确的鼠标动作、组合键及可打印 ASCII 文本，键入回车必须另发 Return。当前实现没有无条件批量点击或自动修改原有文件的功能。若画面存在动画/闪烁，严格帧检查可能拒绝输入，重新观察或使用确定性的命令接口。
- 支持 ZCode 官方内置浏览器面板，不声明未公开的原生 Virtuoso 嵌入/聊天内 iframe 接口；实际 ZCode 版本是否能自动打开 URL、能否把 MCP 图像传给所用视觉模型，需要在本机验收。若模型看不到 MCP 图像，可在 ZCode 内置浏览器中使用 Browser Use 截图获取同一画面，仍需调用 observe 获取新的 frame_id。不能看见图像时不得盲操。

## 验收

在插件源码目录运行 `python -m unittest discover -s tests -v`。仓库的 GUI 测试使用模拟客户机后端，验证工具、帧时效、坐标、输入参数、预览访问与停止等行为；实际 VMware/X11/Cadence 需在安装好的本机环境验证。

ZCode 文档（插件市场、内置浏览器）：
- https://zcode.z.ai/cn/docs/plugin
- https://zcode.z.ai/en/docs/ADE-tools
