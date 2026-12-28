# 从设计要求生成原理图

用户只需要说清目标。没有已有电路时，助手应先选型并在内部核对网表，绘图后展示实际原理图和未满足的指标。无需让用户写网表、分级、端子表或坐标。

## 快速使用

```python
cmos_design(request="设计 1.8 V 共源放大器，负载 5 kΩ，交流增益大于 20 dB")
cmos_design(request="设计 1.8 V 两级 Miller 运放，负载 1 pF，增益至少 54 dB，相位裕度至少 45°")
cmos_design(request="设计 1.8 V 下降沿二分频器，输入 2.8 GHz、50 Ω、0 dBm，负载 10 fF")
```

默认使用 SciPy 差分进化和局部迭代，`search="lhs"` 改用拉丁超立方采样，`search="off"` 只评估给定参数。普通放大器请求会比较共源、共栅和共源共栅，具体拓扑则按要求选取。模拟模型默认 smic018_typ 一级近似，可显式使用 model_card="smic018_tt"（项目已有校准近似），实际模型名和来源随候选输出；两者都不是本次 PDK 仿真。手工指定目标用 `goals={"ac_gain_db":{"op":"min","value":20},"power_uw":{"op":"max","value":2000}}`。直流耦合运放用 gain_db，单位增益交越频率用 unity_cross_hz，开环半功率带宽用 open_bw_hz。物理输入参数 supply_v、load_ohm、load_f、frequency_hz 采用 SI 单位，后者仅用于二分频测试模板。

1. 逐项核对返回的 requirements 和原始需求。内置规则只覆盖常用中文短句和部分英文缩写。助手应把用户明确的数值和区间转成结构化目标。遇到未识别的指标，保留为待验证项并说明。多个电路拆成多次调用。
2. 可选 family 为 auto、amplifier、cs、sf、cg、cascode、miller、inv、tg、nand2、nor2、dff、div2。DFF 和二分频采用下降沿。默认电源 1.8 V，基本放大器负载 5 kΩ，运放负载 1 pF。二分频默认输入 2.8 GHz，50 Ω、0 dBm，负载 10 fF。它们是新建候选的初始条件。若用户要复现原实验，优先使用真实来源和下述层次流程，保留任何缺失值。
3. 工具内部解析含偏置、激励和负载的设计网表，复核连接、体端和信号路径。模拟候选重新求解写出的参数，数字候选只做理想开关检查。导出子电路时将求解器的 0 映为显式地端，逐器件比对端子和参数，再冻结所选输入。使用 0.7.6 的确认与绘图后端生成可编辑 Xschem 图。Xschem 在 PATH 中时才执行外部回读，回读失败停止正常交付。缺少 Xschem 时保留 NOT_RUN。
4. 结果中 MODEL_TARGETS_MET 只表示一级模型和已列目标通过。CANDIDATE_UNMET 表示候选仍有未达成项，检查工作点、数值与范围。LOGIC_ONLY 没有验证模拟电平、时序、功耗或频率。CONNECTIVITY_ONLY 仅用于自拟候选。generic 为通用布局，需进一步检查图面。返回 CMOS_DISPLAY_OPEN 时用工作台展示，在聊天里简要列出未核验项。
5. 在工作台首页输入要求，选择“生成电路图”。模拟设计在没有旧调参会话时显示“调这张图”。滑条只试算，采纳后才改配置。结束自动优化后按“回填并重绘”将本轮最终值重新分析、冻结并出图。暂停时回填已应用的配置，未保存的输入框和未采纳的滑条值不生效。目标和参数有版本检查，回填不得超出原模板范围。若已有其他调参会话，先完成该任务并按用户意图停止。
6. 也可用 `cmos_tune_start(path=files["design.sp"],goals=requirements["goals"],search="de")`。完成后从同一配置版本的 latest.values 取全部参数，调用 `cmos_design` 并使用原 request、实际选定的 family、原电源负载、原 model_card、原 miller_sizing、当前 goals、`search="off"` 和 `values=latest.values`。只交付新生成文件，不覆盖旧图。

## 模拟筛选边界（0.7.10）

自动优化保留初值及优化器最终点，从真实扫描及接受的局部迭代中选入有限候选，逐一序列化并完整求解。按有效工作点、未满足目标数、归一化偏差平方和、功耗依次筛选。扩展 Miller 主模型全部通过的候选之间，先比较同网表另一工艺卡的达标情况，再比较功耗。design.json 保存候选与选择来源。快速数据只能提名，不直接作为通过证据。ICMR 从所有 MOS 导通、饱和的有效标称点连续扫描，记录扫法与边界原因；Miller 目标采用真实单位反馈扫描，不将开环偏置扫描当作同一测量。

Miller 新建候选可指定 miller_sizing="extended"：额外开放偏置参考管及尾管宽度、共同偏置镜长度和二级下拉管长度。输入差分及 PMOS 负载保留八管拓扑，使用新的可调尺寸模板。原默认 standard 和旧参数回填不变；课程默认 extended。该模式同时报告相同尺寸在另一工艺卡上的复核结果，不把一个模型的达标等同于跨卡或真实 PDK 达标。低过驱动（<0.1 V）器件、总电宽到真实指宽的 CDF 映射和实际工艺长度规则均须现场核对。

Miller 原生文件另有 presentation.sch（动态器件名、无冗长尺寸覆盖），保留原 schematic.sch 作为编辑源，准确尺寸见实例属性与参数表。展示副本独立真实网表回读后才记 EXACT；不能声称实际 Cadence 通过。

## 扩展电路和已有网表

超出内置模板时，助手根据要求自行构造候选。简单自定义连接可用 `family="custom"` 和 `candidate={"ports":{"inputs":["a"],"outputs":["y"],"power":["vdd"],"ground":["0"]},"lines":["M1 y a 0 0 NMOS W=1u L=180n","M2 y a vdd vdd PMOS W=2u L=180n"]}`。端口名使用小写，支持显式四端 MOS 和标量 R、C、L、V、I。其他电路使用已有网表工具，单独验证功能和性能。

已有网表的拓扑、模型和参数优先。使用 cmos_netlist_drawing_prepare 和 cmos_confirmed_netlist_draw。层次结构用 cmos_hierarchy_prepare 和 cmos_hierarchy_draw，助手负责模型表及边界方向。不要将已有原图替换成同类模板。未定符号只允许审图。实际导入仅可在单独库内按原说明核对映射、日志、schCheck 与 SPICE 回读。生成候选不会自动执行原生导入、Spectre 或物理验证。

## 交付文件

- index.html 展示原理图、参数、目标和工作点。二分频和 DFF 可单独查看各级。
- design.sp 保留插件变量与测试环境，core.sp 是确认后的子电路。二分频另有 rf_bench.sp，运行前必须提供匹配模型。
- confirmed 目录保存原始确认数据、SVG、可编辑的 schematic.sch、端子记录和回读状态。design.json 保存所选方案、初始值、候选比较和参数历史。
- 所有结果写入独立目录。示例和调参均在本机进行，不自动操作虚拟机或上传电路。

### DFF/二分频器自动层次化（0.7.9）

`cmos_design` 从已确认新候选自动判别唯一 TG 主从锁存链和时钟缓冲，并证明可逆源实例及电气网络映射。得到 `hierarchy` 结果与 `hierarchy.sp`、`hierarchy_equivalence.json`，已安装 Xschem 时还获得真实可编辑 `.sch/.sym` 工程及独立层次回读。平坦 DUT、测试台、尺寸和调参结果保持不变。按 `cmos_help('course')` 的 R13 步骤对新候选真实暂存与比对；实际 Virtuoso 和 PDK 仍待本机证据。已有原始成功电路不适用新模板替换。

0.7.11：原生 Xschem 简洁副本仅显示动态实例名，保持原始网表；实际 SVG 和文字盒审查状态见 native_presentation_visual。Miller 运放候选额外生成独立 SPICE 测试台，不自动填入工艺模型和实测直流校准值。

0.7.12：四种基本放大器、INV/TG及二分频生成独立 `course_benches`，有真实核心哈希、标准SPICE模板和独立CSV测量程序。原 `rf_bench.sp` 指向相同RF动态模板；不再遗漏明确的工艺模型include和最大时间步限制。实际Virtuoso/Spectre/PDK及签核不自动执行。
