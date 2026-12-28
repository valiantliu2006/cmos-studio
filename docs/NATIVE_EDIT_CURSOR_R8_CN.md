# R8 实验性原生控件操作（未在真实 Virtuoso 验收）
仅 feature 分支。R8 新增 source-bound 原生 Move、已确认的 Add Instance 放置、Wire Name 放置流程。

1. 从产生原始仿真波形的真实 source OA 用 R5 只读捕获工具导出并 compile，取得 source_snapshot 与 canonical SHA256。保留原始图、PDK、所有参数、端子及网络名称。打开独立可丢弃的 schematic 工作副本，先核对 library/cell/view 和实际完整标题。
2. 使用 cmos_gui_observe 获取原始截图及一次性 frame_id。所有坐标取自实际屏幕像素，不是 SVG/OA/推测快捷键。窗口标题、尺寸、原始截图摘要、工作副本身份、实际控件模式每步明确确认。计划中包含完整原捕获摘要及目标实例/主单元/参数或确切端子网络；不可把参考 fixture 冒充真实捕获。
3. cmos_cursor_edit_plan 的 operation=move_instance，geometry={control,anchor,drop} 分别为真实 Move 控件、已确认实例原坐标和目标坐标。依真实截图确认 mode=move_control_visible、move_mode_instance_anchor_confirmed、move_preview_expected_instance 顺序；每次 cmos_cursor_edit_step 只做一个左击，返回新截图。
4. operation=place_instance，geometry={drop}：先在真实 Virtuoso Add Instance 表单内确认从原捕获得到的 master、实例名和全部参数，确认当前目标副本中不存在该实例，且预览鼠标状态已真实进入放置模式。mode=place_preview_exact_master_instance_params_confirmed_and_target_instance_absent；此工具只落下一个已确认预览，不填猜测的 CDF 或菜单坐标。
5. operation=label_wire：先用原生控件打开真实 Wire Name 窗口并查看实际标题、矩形、输入空框和确认控件。geometry={dialog_title,dialog_rect,field,accept,wire}；instance 和 terminal 都必须是捕获中原生名称；网名从捕获端子的 net 取得，不允许另造。逐步确认 wire_name_form_empty、wire_name_field_focused_empty、wire_name_exact_text_visible、wire_name_placement_active；分别点空框、键入确切 ASCII 网名、点确认、点目标真实线段。若已有内容或任何模式/标题不符，停止。不能用普通文本代替网名。
6. 每次调用 step 均须确认实机工作副本、坐标仍准确、原捕获实例/端子身份。和旧 wire 计划互斥，计划中途禁止通用 GUI input 绕过。若发生不确定，禁止盲目重放/撤销；停止 GUI 会话，再观察真实图面。任何缩放/切换前台等先停。没有自动保存、Check & Save、任意键、shell 执行。
7. cmos_cursor_edit_finish 仅在最后新观察中结束状态，review=VISUALLY_INSPECTED_NOT_NETLIST_VERIFIED。它不会提供电气验收，原生目标必须用 R5 重新只读捕获后比较全部实例/模型/参数/端子/网络及原始 Spectre 测试。实际原生 Add Instance 表单、Move、Wire Name、OA 保存均 NOT_RUN（云端只做模拟 guest 和实际 MCP 调用），不可宣称成功原生绘制。
