# 运放测试台与原生展示图（0.7.11）

## 使用
1. `cmos_course(experiment="exp2", search="de")`。在本次 manifest 的 Miller 项查看 `opamp_benches` 和 `fixture_views`。核心网表与测试台中的副本 SHA-256 相同。闭环、开环层次图和独立 SPICE 激励文件分别存放；层次图的激励由端口表达，不应假装已经执行仿真。
2. 在新工作副本完成实际 PDK 模型、CDF 端口与尺寸映射，保留原有成功实验工程。自行提供 `models.inc` 与实测 `open_bias.inc`；缺失时不得运行及申报通过。
3. 先跑偏置跟随器，检查八个 MOS 的导通、饱和与输出余量，再跑开环 AC/瞬态及共模。开环 AC 差模源为两个 0.5 V 反相小信号；瞬态示例为两个峰值 100 µV、1 MHz 的反相信号。
4. 闭环例题的两路输入电阻均 100 Ω，反馈电阻 100 kΩ，保留等直流源的原始测量另加独立直流校准对照。若未校准时输出饱和，如实记录，不用校准结果覆盖原测量。理想单极点参考不等价于实际 Cadence analogLib 模型。
5. 按测试台 README 导出实测 CSV。调用 `cmos_opamp_measure(path="...", analysis="open_ac")`；还支持 closed_ac、transient、icmr。以实际差模输入归一化。开环相位裕度仅在单位负反馈条件为估计，不是任意实际反馈回路的 STB 测量；闭环不报告该估计。共模为实际采样区间，不外推。
6. 每个新候选的 `presentation.sch` 为动态实例名简洁副本；实际 Xschem 电气回读通过后才尝试 `presentation.svg`。有 Inkscape 时查真实文字盒、边界以及实例清单。缺少工具时不填造结果。宽分频器优先展示层次图，细线版并非原生 Virtuoso/OA 工程。

## 独立验证范围
实际 Xschem 回读验证设备、连接和数值，不能证明 PDK/CDF、Virtuoso Check and Save、Spectre、DRC、LVS、PEX。曾用独立通用 Level-1 MOS 模型执行 ngspice 九个分析以检验测试台语法、测量流程与直流偏移影响；该模型并非 SMIC 工艺，也不作为课程达标证据。所有课程正式证据仍为 NOT_RUN。
