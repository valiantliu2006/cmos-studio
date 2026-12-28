// Official ZCode hook format. Context only, no filesystem, host API, subprocess,
// URL execution or permission escalation. Optional: requires Node on PATH.
let raw = "";
process.stdin.setEncoding("utf8");
for await (const chunk of process.stdin) raw += chunk;
try {
  const input = JSON.parse(raw), event = input.hook_event_name ?? input.hookEventName;
  let context = "";
  if (event === "SessionStart") {
    context = "CMOS Studio 显示约定：用户首次请求打开/启用工作台但还没有电路任务，调用 cmos_display(open)，仅打开空工作台；不擅自启动 VM 或调参。实际 CMOS 工具返回 CMOS_DISPLAY_OPEN 时，先用官方 Browser Use 打开或复用该完整本地 URL 并确认窗口可见，再继续任务。无该标记时遵循用户的手动显示设置；不要在无关任务中弹出窗口。";
  } else if (event === "PostToolUse") {
    const tool = input.tool_name ?? input.toolName ?? "";
    const result = JSON.stringify(input.tool_response ?? input.toolResponse ?? "");
    if (/(^|__|:|\/)(cmos_display|cmos_design|cmos_course|cmos_tune_start|cmos_gui_control|cmos_panel)$/.test(tool) && result.includes("CMOS_DISPLAY_OPEN: http://127.0.0.1:")) {
      context = "显示尚需宿主动作：读取本次工具结果中 CMOS_DISPLAY_OPEN 后的完整 URL，用 ZCode Browser Use 选中已有 CMOS Studio 标签并导航，或新建标签（会展开右侧面板）。确认页面已显示；若 Browser Use 不可用才交给主人手动 URL，不要宣称已经打开。";
    }
  }
  if (context) process.stdout.write(JSON.stringify({hookSpecificOutput:{hookEventName:event,additionalContext:context}}));
} catch { /* optional context must not block the task */ }
