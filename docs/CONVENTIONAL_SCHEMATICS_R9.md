# R9 — 电路拓扑优先的原理图预览

前版的连线覆盖率、面积和交叉数不足以验收原理图。本版先按实际的器件端子、网络和局部功能识别电路拓扑，再按真实电路的表达形式布置。仅严格匹配的电路采用专用模板；未知/未通过检查的电路回退通用预览，并在报告中明确不是已验收图。

参考：
- [University of Delaware analog IC lecture index](https://www.eecis.udel.edu/~vsaxena/courses/ece5411/s15/Lectures.htm) — CS, source follower, cascode, current mirrors and differential pairs.
- [Iowa State EE435 lecture 13](https://class.ece.iastate.edu/ee435/lectures/EE%20435%20Lect%2013%20Spring%202010.pdf) — two-stage Miller compensated topology.
- [Cornell ECE5745 CMOS sequential notes](https://www.csl.cornell.edu/courses/ece5745/handouts/ece5745-T10-cmos-sequential-notes.pdf) — transmission-gate master/slave DFF main path and feedback.
- [KiCad Eeschema documentation](https://docs.kicad.org/master/en/eeschema/eeschema.html) — wire-to-pin connections, same-name nets and junction semantics (general drawing conventions, not an assertion of Virtuoso native compatibility).

采用实际同网源漏端子匹配，而非器件名字；PMOS/NMOS 横向并联传输门，互补时钟，真实 D/S/B/G；反相器上拉/下拉堆叠；主从 latch 主通路单向从左至右，反馈从下方回到存储节点；差分左右镜像及尾电流实线、镜像负载、Miller 补偿跨两级；放大器分压中点、输入输出耦合及真实负载；运放负反馈符号；分频器 QBAR 到 D 真实短反馈、RF 耦合偏置与独立供电。全平坦 core 保留真实完整 instance IDs，若共同子层级前缀可无歧义省略，仅图面显示短名，报告与 plan 提供完整映射。通常优先分层图阅读。

专用模板额外硬检查：真实边界全有实际线、主要信号每个网一个连续岛、只允许明确识别的电源/偏置/时钟（全 core 的远程 QBAR 反馈）采用精确同名标签、没有无端子线头、没有文本截断/走线穿字/重叠/交叉。原参数不改变，report 仅显示已提供的来源字段，无值不猜。模型几何与电气值分离。逻辑图预览并不生成物理金属，也不等同于原始 OA、Spectre 或 DRC/LVS/PEX 验收。
