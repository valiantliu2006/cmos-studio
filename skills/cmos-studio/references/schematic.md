# 网表驱动的无异网交叉原理图

## 本地助手执行流程

1. 使用 `cmos_describe(path=...)` 确认实际元件、输入输出、工艺和网表警告。
2. 用 `cmos_analyze` 或 `cmos_optimize` 生成该网表的结果，参数以用户指定/优化后的值为准。
3. 用 `cmos_panel(source="analysis")`、`source="optimize"` 或明确的结果 JSON 路径生成。扫描/灵敏度图显示其本次基线参数的快照，不是某个最优扫描点，也不借用上次分析。
4. 检查工具返回的原理图验收状态：宽版、窄版异网交叉 0。查看实际 SVG/HTML，确认功能单元、符号、标签可读。若未生成，检查网表完整性（尤其受控源），重新运行对应工具。
5. 同名网络标签是唯一连接标识之一：相同名字即相连，不能因为标签分散而修改网表。输出端标为 OUT，0 (GND) 是地。空心圆为标签终端，实心点为真实分支。MOS 上下端根据其类型固定显示 D/S，栅极在左、衬底在右；悬停端口可看端口名及已有直流工作点。
6. 如果图形不够清楚，改进布局算法或将复杂网表分级显示；不能改变真实电路、隐藏端口、删线、让不同网络接触或绘制假接点。布局图与仿真验证互相独立。

## 实现与边界

- `api._circuit` 序列化网表的完整端口、受控源控制端和控制源名称。
- `cmoslab.schematic` 创建显式端口；按 MOS 类型和漏极共享关系放置，其他器件靠近相关网络。使用固定正交网格和保留区，避免器件/文字；带转折代价的 A* 连接邻近同网端口。
- 独立网络禁止占用同一布线网格点。长距离/高扇出/不可布通的连接回退到**完全相同的网络标签**；多个同网布线岛各有一个标签。地/电源通常使用局部标签。没有对所有网表都能全连线无交叉的保证。
- 渲染前校验正交网格、端口身份、布线阻挡、异网占用及每个连接岛的端口；校验失败即停止，旧版快照缺控制端信息时提示重新分析。
- 本模块是 HTML/SVG 解释性原理图，不是 Virtuoso schematic cellview，更不是 PCB/IC 物理布线、DRC 或 LVS；不能替代仿真/电气验证。暂不做数字单元自动分层或最佳人类布局。

## 回归验收

在仓库目录运行：

    python -m unittest discover -s tests -v

覆盖仓库两级米勒运放、四种基本放大器、反相器反馈锁存结构、受控源、长层级网名、旧结果隔离以及人为错误交叉。测试比较网表与 SVG 的每个端口、所有实体连线异网占用、每个连接岛的标签；宽版与窄版单独检查。

## 从设计要求直接到可编辑原理图（网表先行）
不要求用户填写 stage 或几何 JSON。内部形成能够解释、可分析的完整候选电路网表，必要时先使用 cmos_analyze / cmos_optimize 验证指标；冻结最终候选：`cmos_netlist_drawing_prepare`，检查其返回的精确设备和端子，再把相同 netlist/model_types/ports 与返回 digest 交给 `cmos_confirmed_netlist_draw`。输出标准 Xschem 可编辑 .sch 和只读图，真实 Xschem 在 PATH 时自动电气读回，比对失败不得接受。网表未验证性能时如实指出；不要要求用户手动分组或复制自己的中间 JSON。若目标为实际 Virtuoso，**优先原生 File → Import → SPICE (SpiceIn)**，使用生成的 confirmed.spi 和 mapping_request.json；`cmos_spicein_stage_guest` 只复制到已运行 VM。用 GUI observe 验证实际表单及本机 PDK/CDF mapping，导入全新工作库，检查日志/原生 schCheck/网表读回；不覆盖原始 cell。实机不可用时仅交付导入资料并标明 NOT_RUN。

## 多层次原始网表（R11）

给定设计要求后由助手内部确定候选网表，不让用户手填布局。若使用多个 `.SUBCKT` 及 `X` 调用，优先 `cmos_hierarchy_prepare` → `cmos_hierarchy_draw`，保留层次/端口顺序/作用域和显式标量 PARAMS 默认值及覆盖值；绘图接口所需的模型类别和端口方向从真实已知定义取得，不猜 PDK。`unresolved_symbols` 只适合明确的未定参考，不可导入成实际电路。Xschem 展开预览有独立实际电气回读及完整来源映射，不是原生层次导入网表；图面若回退 generic，仍需按规范重排。Virtuoso 优先原生 SpiceIn：`cmos_hierarchy_spicein_stage_guest` 只复制经哈希核对的原层次网表及映射表；在真实 GUI 中仅导入全新独立库，所有子单元和器件绑定须查实，不覆盖原电路。导入后查日志/实际 schCheck，导出含每个 cell 的 PININFO 的严格 SPICE，用 `cmos_hierarchy_compare_spice` 逐端口、实例、参数比较。比较成功不等于已经实际观察过 native 日志或 PDK 验证。其他方言先明确转换和校验，不能忽略内容。

### R12：可编辑的原生 Xschem 层次图

`cmos_hierarchy_draw` 在可用的 Xschem 安装环境会实际创建各 cell 的 `.sch` 和由工具生成/调整的 `.sym`，并运行层次 SPICE 读回，核查真实源文件路径、每个子单元、端口顺序与 I/O/B、参数默认与覆盖值、实例及 MOS D/G/S/B。`native_xschem_hierarchy.comparison=EXACT_REAL_XSCHEM_HIERARCHY` 时通过此独立工具的电气层次复核，`native_xschem_top` 是可打开的原顶层；须保留同目录所有 `.sch/.sym`。这不是 Virtuoso OA 或真实性能验收。没有 Xschem 为 NOT_RUN，原生读回失败为 FAILED；仍可使用已有明确分图和展平独立预览，不把失败当成功。未确定尺寸仅符号参考，拒绝实际 SpiceIn 暂存。优先用真实已配置 Virtuoso 的 SpiceIn 和原始网表回读，绝不覆盖原始成功电路。
