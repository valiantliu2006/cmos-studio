---
description: 执行 CMOS 课程实验，生成独立候选、仿真证据、验收清单和逐项报告
argument-hint: "[all / exp1 / exp2 / exp3] [补充要求或续跑目录]"
---

用户指定的范围和补充要求

$ARGUMENTS

现在执行选定的课程任务，缺省执行 all。先调用 cmos_status 和 cmos_help(topic="course")，逐项落实其中的流程。使用当前工作区的实验手册和已有工程。禁止改写原项目、抓取凭据、替换原始成功网表或向外提交作业。

没有可续跑清单时运行 cmos_course(experiment="all", search="de", n_scan=24)，范围改为用户指定的实验；如果明确要求旧运放模板或已归档校准近似卡，分别传 miller_sizing="standard" 或 model_card="smic018_tt"。在新建候选回填时保持清单内的模型卡和尺寸模式。收到 CMOS_DISPLAY_OPEN 就在 ZCode 官方浏览器打开或复用工作台。清单只记录候选，继续用实际本地工具做工作副本、验证、调参、仿真、证据整理和报告。缺资源时隔离受阻步骤，完成其余部分，保留可恢复记录。只依据实际证据声明通过。最后给出每项验收结果、报告文件和剩余阻塞。

实验二单独执行 `opamp_benches/README.md` 的偏置跟随、开环、闭环未校准和校准对照、理想参考、共模扫描。两套 `fixture_views` 为分层原理图、激励另在 SPICE 文件；不使用未安装的模型做签核。数据导出后用 `cmos_opamp_measure` 自动核对，明确区分真实环路 STB 与单位反馈近似。

实验一和三的 `course_benches` 另含标准SPICE、核心哈希和CSV导出说明。EXP1 保留输出负载，分别做 DC/AC/瞬态和共源输入/输出阻抗；EXP3 独立进行逻辑、RF、无激励/静态、匹配网络；分别报告总开关平均功耗与指定静态增量，禁止用单次输入宣称最高频率。工具 `cmos_amplifier_measure`、`cmos_divider_power_compare` 只处理已导出数据，不是实际PDK签核。
