---
description: 通过聊天操作 VMware 中 Virtuoso，同时在 ZCode 内置浏览器显示实时桌面；按用户的电路任务观察、操作、验证。
argument-hint: "[Virtuoso 任务]"
disable-noninteractive: true
---

用户任务：$ARGUMENTS

读取 cmos_help(topic="virtuoso-gui")，调用 cmos_status 检查环境。
若用户请求操作 Virtuoso，调用 cmos_gui_control(action="start")；若返回 CMOS_DISPLAY_OPEN，立即用 ZCode 官方 Browser Use 打开或复用工作台标签并切到 Virtuoso（新建标签会展开右侧面板），确认实际显示；无法自动打开则提供 URL，未返回标记时尊重手动显示设置。
调用 cmos_gui_observe 获取实际图像与 frame_id；根据图像使用 cmos_gui_input 一次执行一个明确操作，再观察返回图像，继续完成任务。不要根据过期截图猜坐标。能用网表、Spectre、OCEAN 可靠完成的任务优先使用相应 MCP 工具，通过 GUI 核对结果。涉及未授权覆盖、删除设计、修改系统配置或登录凭据时停下来询问。
完成后报告实际核对的结果、未完成项与预览状态；用户说停止时调用 cmos_gui_control(action="stop")，保留 Virtuoso 和虚拟机运行。
