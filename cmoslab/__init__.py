"""cmoslab：网表驱动的 CMOS 电路建模、分析、调参与 Cadence 桥接。

模块一览
--------
units / expr / process / netlist   基础：单位、表达式、工艺卡、网表解析
mosfet / dc / mna / ac             引擎：器件模型、直流、小信号矩阵、频域分析
metrics / topology / bias          指标、拓扑识别、偏置↔小信号耦合
sweep / optimize                   扫描与优化（粗扫描 → 迭代）
vmware / spectre / cadence         VMware 通道、Spectre 导入导出、校准与回写
panel                              智能展示面板
studio                             会话状态（MCP 服务器用它）
"""
from __future__ import annotations

__version__ = "0.7.10"
