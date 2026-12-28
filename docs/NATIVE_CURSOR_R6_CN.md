# 原生 Virtuoso 鼠标绘线 R6（实验功能）
此入口是对既有 X11 GUI 控制的限定扩展，不是新的 OA 直接写入后门。它操作实机的原生 Thin Wire 控件和真实原理图画布，不能使用预览 SVG 冒充 Cadence 原生图。当前云端没有真实 Virtuoso，因此鼠标链、标题守卫、状态机等离线测试，不等于已在真实 VM 绘线。

1. 本机 ZCode 使用已有普通用户 VM 配置，先载入真正产生成功波形的原 schematic，按 r5 只读捕获核对。仅在独立工作副本操作；原图不改，禁止覆盖既有 view。
2. 调用 cmos_gui_control(start) / cmos_gui_observe；PNG 的原始像素坐标和实际 foreground title 是观察数据。目视确认实际工作副本、完整名称、Thin Wire 控件位置（不是 Thick Wire/Bus/矩形/装饰线）、画布范围及将连的实际端子。
3. cmos_cursor_wire_plan(width,height,target_title,target_cell,source_cell,canvas,wire_control,points)：像素坐标必须取自实际当前画面，禁止从逻辑 SVG 直接换算或猜测；正交路径仅限 2~24 个互异点、在画布内部，控件在画布外。报告计划哈希。
4. cmos_cursor_wire_step(frame_id,plan,index=0,observed_mode="thin_wire_control_visible",confirm_work_copy=true,confirm_points_still_aligned=true)：点击控件。一旦实际截图显示正在 Thin Wire 模式、坐标仍准确，以新的 frame_id 调用下一步，observed_mode="thin_wire_active"。单次仅一个点击，每次核验新图；不要自动批量重放。若弹窗、切换焦点、缩放、脱离绘线模式或标题变化，停止而非猜测。出现可能已部分执行的错误，关闭 GUI 控制会话后先人工检查，不自动撤销或重试。
5. 结束端子必须实际落在正确吸附点；截图检查后调用 cmos_cursor_wire_finish(...,electrical_review="VISUALLY_INSPECTED_NOT_NETLIST_VERIFIED") 仅释放步骤控制器。不会自动保存，不等于连线成功。真实网络标签/器件实例移动/端口与 CDF 更新仍需实机核验；用 Virtuoso 自身 Check & Save 和只读回导、Spectre 对比验收，出现差异停住。当前未认证真实按钮位置、实际点击结束模式、OA 结果、电气一致性。
6. 标题、屏幕尺寸、旧观测摘要、一次令牌、顺序和每步手动观察都受检查。标题读取仅限当前窗口，X11 guest 执行前再严格比较完整标题。实际 X11 仍有很小事件竞态，不能保证原生工具模式；仅在可安全丢弃的工作副本使用。

官方背景：Cadence Community "Virtuoso graphical window - get absolute scale", https://community.cadence.com/cadence_technology_forums/f/custom-ic-skill/48037/virtuoso-graphical-window---get-absolute-scale/1375334 ，说明窗口和画布/视图范围并非同一坐标系。这里不把预览网格直接当原生像素。

下一步：真实窗口验证、三实验实际端点/控件标定、真实 OA 导出→ native 薄线/标签→回读，然后再选择性集成。现在禁止把 mock 当真实实机验证，禁止把实验模块整体并入主插件。
