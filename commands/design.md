---
description: 输入设计要求，由 CMOS Studio 内部拟定、核对并冻结网表，自动绘制原理图
argument-hint: "如 1.8V 共源放大器，负载5kΩ，交流增益大于20dB"
---

设计要求　$ARGUMENTS

读取 cmos_help(topic="design")。保留用户全部要求，调用 cmos_design(request=用户的设计描述)，需要时补充 SI 单位和结构化指标。用户给出已有电路时按其原始模型和层次走确认绘图工具。不要向用户索要布局描述或要求用户自己写网表。收到 CMOS_DISPLAY_OPEN 时打开对应工作台，核实图面可见。逐项对照设计目标，只报告实际测得或模型算出的数据，明确未满足和未验证项。
