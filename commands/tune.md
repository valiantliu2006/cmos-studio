---
description: 通过聊天启动实时自动调参工作台，显示测量、迭代轨迹，用户与 AI 共享编辑目标和参数。
argument-hint: "[电路、目标及固定参数]"
disable-noninteractive: true
---

用户任务：$ARGUMENTS

读取 cmos_help(topic="tuning")，调用 cmos_status、cmos_describe 核对网表。调用 cmos_tune_start，若返回 CMOS_DISPLAY_OPEN，立即用官方 Browser Use 打开/复用统一工作台标签并导航到调参视图，确认右侧面板实际显示后再继续；无法自动打开则给出 URL。未返回标记时尊重手动显示设置。用户可直接编辑界面，也可用聊天要求助手通过 cmos_tune_edit 修改同一配置。保持已明确授权的目标、范围和锁定值。查 status 跟踪阶段、真实结果和可行性；版本冲突先重新读取并核对。结束后将唯一结果 JSON 传给 cmos_panel，必要时 Spectre 复核。用户说暂停或停止则调用 cmos_tune_control 对应 action。
