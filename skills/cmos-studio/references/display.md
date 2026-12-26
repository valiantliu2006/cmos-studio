# 统一显示工作台与默认展开（0.6.1）

## 默认行为

- ZCode 插件配置新增 **默认展开工作台**（auto_expand，默认 true）。通过 MCP 环境变量读取；更新设置后新建任务或 /reload。
- 用户明确要求启用/打开显示（包括尚无电路任务）时，调用 cmos_display(action="open", view="auto")。这只启动本地空工作台，不开启 VM、不开始调参、不修改电路。
- 启动 cmos_tune_start、cmos_gui_control(action="start") 或成功生成 cmos_panel 后，若默认展开开启，工具返回 `CMOS_DISPLAY_OPEN: http://127.0.0.1:.../` 标签。助手下一步立即用官方 Browser Use **打开/复用并选中**该完整 URL，确认右侧面板实际可见后再执行后续任务。
- 同一个 MCP 进程维护一个稳定工作台 URL。源视图使用 URL 片段 #tuning、#virtuoso、#report；切换不结束其他运行中的任务，未提交的调参表单保持在原会话。
- 已打开窗口时优先复用标签，不为每次测量新建页。status、observe、input、edit 和进度轮询不触发抢焦点。用户主动关闭/隐藏面板后不循环打开；下次用户请求显示或启动新任务再打开。
- auto_expand=false 时不输出自动打开指令；可随时 /workbench 或 cmos_display(open) 手动打开。关闭显示服务不会退出 Virtuoso 或停止调参；原直接调参、GUI URL 和独立报告仍可用。

## ZCode 支持边界

ZCode 官方 Browser Use 文档说明：Agent 新建浏览器标签页时右侧浏览器面板会展开。
https://zcode.z.ai/en/docs/browser-use

在 ZCode 设置 → 浏览器控制（Browser Use）开启内置浏览器控制，确保官方 Browser Use 插件启用；改设置后开启新任务。请使用桌面客户端，并让当前任务处于前台。背景任务不保证切换可见 UI。

公开插件接口没有“打开插件开关立即展开宿主窗口”的事件/窗口控制 API。SessionStart/PostToolUse hook 只向助手注入上下文，不直接操控 ZCode 或外部浏览器；它们使用官方示例的 Node 进程，Node 若未在 PATH 上，MCP 工具说明、技能和 /workbench 仍可实现默认流程。不开启无关任务窗口，不写入客户端私有配置。

如自动打开不可用，在聊天中输出完整 URL，用户粘贴进 ZCode 内置浏览器。实际窗口展开、宽度和焦点由宿主控制；不声称 Python 已操作宿主 UI。

## 展示和安全

工作台满高布局，Virtuoso 默认同时适应窗口宽度和高度，可以切换实际尺寸。调参页适应窄侧栏，独立指标和编辑表格保持完整。分析报告在隔离的沙箱 iframe 中显示；报告原有独立文件及聊天内嵌入口仍保留（宿主可用时）。

统一展示服务仅监听 127.0.0.1，随机 token，校验 Host。只提供当前调参/GUI 会话的固定路由和当前已生成报告，不代理任意 URL，不接受文件路径，不提供 GUI 输入接口。调参编辑验证同源、参数及 revision；旧会话 iframe 不得编辑新会话。报告不获得主页面同源权限。关闭窗口不改变求解器或 VM 状态。
