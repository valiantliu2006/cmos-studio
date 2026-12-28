# EXP1 / EXP3 standard SPICE test benches (0.7.12)

从新候选运行 cmos_course(experiment="exp1" 或 "exp3")。清单 course_benches
包含每个文件 SHA-256 和原始 core.sp 哈希。独立测试台及读数工具不运行或证明
真实 Cadence/Spectre/SMIC18mmrf。仅实际工艺模型映射、原生操作点和波形、
完整物理检查可支持课程验收。不能覆盖用户历史成功的原理图、仿真或报告。

## EXP1
- 四种基本放大器保持已确认原网络、内部输出负载（课程为5kΩ）及耦合电容。
  实际模型需要单独提供 models.inc，不重复加 5kΩ。参考激励为 AC 1 V，
  1 MHz / 100µV 峰值正弦；直流源参考为半供电，耦合后实际栅/源偏置仍须检查。
- DC 实际工作点须保存每个 MOS 的导通和饱和区、各节点电压及电流。可导出 device,id_a,vgs_v,vds_v,vdsat_v,on_sat（0/1真实器件区域标志），调用 analysis="op" 并传清单 mos_instances 为 expected_mos，检查覆盖及标志一致性。跟随器
  没有16 dB目标；其原有 −3 dB 仅内部搜索。CS、CG、cascode 需实际增益超过16 dB。
- AC 扫频1 Hz–10 GHz，参考频率1 MHz；报告真实增益和相位完整曲线。
  CSV freq_hz,vin_re_v,vin_im_v,out_re_v,out_im_v，调用 cmos_amplifier_measure(analysis="ac")。
  实际输入非零，插值必须存在真实且足够密的频率括区；不外推。
- 瞬态 CSV time_s,vin_v,vout_v，analysis="transient"，选择稳态起点和实际频率，
  用整周期基波拟合得到幅值与相位，不用绝对峰值混入 DC。
- 共源 input_z 和 output_z：CSV freq_hz,v_re_v,v_im_v,i_re_a,i_im_a。
  输入用 V(vin) / I(VINPROBE)，正常负载。输出保持输入 DC，令其 AC=0；
  ITEST 正向从地注入 out，I(VOUTPROBE) 为实际电流测量。保留含 5k 负载的实际端口结果；如确知并联负载，
  可传 parallel_r_ohm 和 parallel_c_f，对 Y=I/V 减去外加负载导纳。
  抵消病态时不报去嵌值。耦合电容仍在端口模型内，不冒称器件内在阻抗。
  实测阻抗完整曲线与直流数据仍需本机保存。

## EXP3
- INV 使用显式 0–1.8 V 示例脉冲；TG 用互补控制和独立输入，
  关闭时电容节点可保留电荷，不把 OFF 错说为强制 0。
- RF 源为 50 Ω、0 dBm 可用功率，开路正弦峰值约0.632 V，
  理想匹配后峰值约0.316 V。实际输入测量节点是耦合和偏置后的 clk。
  匹配网 100 Ω/100 Ω 分压，1 µF 参考隔直，10 fF 负载；
  实际 SMIC rppo、端口与 CDF 按手册确认。独立 bias 和 core 供电。
  测量 I(VPROBE) 进入核心，不能把偏置支路纳入。
- RF 动态、RF 无输入激励的匹配静态、预先切换后固定高/低电平三种静态条件
  分开。高/低保持各含奇/偶前置时钟次数，必须读回实际存储状态，不能由时钟次数猜状态。静态时钟、输出轨及电流都必须在测量窗稳定才允许与有效分频比较。
  cmos_divider_power_compare(dynamic_path, static_path, dynamic_start_s, static_start_s,
  static_condition="rf_idle" 或 "held_low"/"held_high") 使用两个真正不同的 CSV。
  同时报实际总开关时均功耗和明确静态基准下的增量，负增量如实记录；
  不自动替教师定义，也不隐瞒偏置静态或未稳定结果。输入输出 CSV
  time_s,vin_v,vout_v,icore_a（正向进入核心）。
- 实际前仿要求输入 >2.6 GHz，后仿 >2 GHz；上升/下降沿 10%–90%，
  输出周期的1/12及输入周期的1/12均记录，明确课程采用哪个 T。
  后仿静态<6mW、最大频率动态<5mW仅由真实结果和定义验收；
  单次输入频率不是最大频率。采用实际升频扫描和后仿，保留失败条件。
- 匹配网另含纯无源和带核心的 DC/AC 测试。端口阻抗从 V(pin)/I(VINPROBE)
  计算，排除源串联50Ω，注明无源/实际核心负载区别。
- 独立 RF 层次原理图的电源和信号源为外部显式真实端口。实际标准 SPICE deck
  中含两个0 V测量探针。该图保留确认 flat 子单元，原先已派生的
  CLKBUF/DFF/INV/TG 层次另行保存，均不替代原始成功OA。实际后仿必须确认提取
  网络、版图级DRC/LVS/PEX及其测量同属于同一个设计版本。
