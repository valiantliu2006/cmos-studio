# R10: 先确认电气网表，再自动生成真正可编辑的原理图

## 工作流

用户只给设计要求，助手先进行电路拓扑推理、选择实际可用 PDK 模型和参数、给出候选网表；有指标时使用已有分析/扫描/迭代调参工具，不得把图面验证当作设计指标验收。内部调用：

1. `cmos_netlist_drawing_prepare(netlist, model_types, ports)`：冻结完整候选，严格语法、端子和显式边界校验，返回 source_sha256。无需让用户把电路逐级分组、填独立几何 JSON。
2. `cmos_confirmed_netlist_draw(..., expected_source_sha256, output_name)`：同一网表生成按电路拓扑优化的图、**Xschem 原生可编辑 .sch**，使用 Xschem 自带标准 symbol 与真实导线和端口，不重新实现成熟编辑器的符号系统。若安装 Xschem，实际运行其 CLI SPICE netlist 输出并逐实例比较完全相同的 D/G/S/B、模型、值、参数、端口方向和顺序；无安装则明确 NOT_RUN。通用几何 fallback 不声称已通过专用图面标准。
3. Virtuoso 路线：优先采用 **Cadence 自带 File → Import → SPICE (SpiceIn)**，不是自己模拟数据库或盲点画图。插件从冻结网表构造独立新工作 cell 的 `confirmed.spi`，保留端口顺序并附 PININFO，同时生成 `mapping_request.json`，要求实际 CDF mapping。调用 `cmos_spicein_stage_guest(output_name, expected_source_sha256)`，仅把两份已验文件复制到已运行的普通用户 VM 全新文件夹，不启动 VM、不修改已有 OA。通过已打开的 Virtuoso 界面观察并操作实际 SpiceIn 表单，必须先核验所有映射、目标新建独立测试 library/cell；然后实际 import、查 SpiceIn log、schCheck、原生网表导出回读并逐器件/网络/参数比对。映射缺失、日志错误、读回不等同即停止；不要声称成功，也不要改原始成功波形对应 cell。若 SpiceIn 无法满足原生布局规范，再按实际 OA 端点做调整。

在确认图面前应保留 `confirmed_source.json`、`confirmed.sp`、`plan.json`、`schematic.sch`、`xschem_receipt.json`；如存在 `confirmed.spi` 和 mapping_request.json，表示只准备导入，不是原生成功。没有实际 PDK 或设备映射时不得自动猜测 n18/p18 的 W、NF、M、CDF callback 或 supply/global net。

当前严格支持平坦 SPICE 的 M（显式四端及 w/l）、R/C/L 及标量 DC V/I、简单字面数字/参数标识符，以及单个独立 .SUBCKT，保留其原端口顺序。拒绝多个子电路、调用 X、模型引用文件、复杂参数表达式及波形源；可另行实现经过验证的层次解析。对 Xschem 能保留但 Virtuoso 可能拒绝的 "/" 层次名，不静默替换，暂不生成 SpiceIn 导入包。未知模型必须明确 polarity。m=1 是标准 Xschem symbol 隐式默认，读回中单独归一；其余原参数不改。引用的课程资料中符号宽度未测定时保持原符号，不补猜。

## 复用成熟实现与依据

- [Xschem 上游](https://github.com/StefanSchippers/xschem)：使用实际独立安装 CAD 程序和它的标准 devices/*.sym，未复制 GPL 程序或符号进 MIT 插件。验证使用 Debian Xschem 3.4.4。软件可选，不要求用户安装其他工具替代 Virtuoso。
- [Cadence Community: schematic creation using SKILL](https://community.cadence.com/cadence_technology_forums/f/custom-ic-skill/36821/schematic-creation-using-skill)：原生推荐先用 File→Import→SPICE；实机配置以本机 Help 为准。
- [Cadence Community: standard cell import and device mapping](https://community.cadence.com/cadence_technology_forums/f/custom-ic-design/45223/how-to-import-schematic-of-standard-cell-library-into-virtuoso)：PDK device map/port information 必需。
- [Eclipse ELK](https://eclipse.dev/elk/) / [netlistsvg](https://github.com/nturley/netlistsvg)：后续适合未知图的通用拓扑布局与正交路由，但数字网表风格不自动等于模拟 IC 的表达规范；本轮未把它们引入运行依赖。

**边界：** Xschem 电气网表读回可真实验证。Virtuoso 当前机器不可访问；SpiceIn 真正原生 import、schCheck、Spectre、DRC/LVS/PEX 都是 NOT_RUN，不应混淆。
