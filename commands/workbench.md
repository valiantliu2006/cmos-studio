---
description: 打开或恢复 CMOS Studio 统一实时工作台，以展开的右侧浏览器面板查看 Virtuoso、调参及分析报告；不自动启动任何计算。
argument-hint: "[home / tuning / virtuoso / report；默认 auto]"
disable-noninteractive: true
---

调用 cmos_display(action="open", view=用户指定视图或"auto")。读取返回的 CMOS_DISPLAY_OPEN 完整 URL，立即使用 ZCode 官方 Browser Use：
1. 已有 CMOS Studio 标签时选中并导航到此 URL；没有时新建标签（官方内置浏览器会展开右侧面板）。
2. 核实工作台实际可见。不要只在聊天输出 URL，也不要额外打开系统浏览器。如果 Browser Use 不可用，说明限制并给出手动 URL。
3. 仅打开显示窗口，不擅自启动 VM、调参或覆盖设计。用户关闭显示并不结束原任务。
