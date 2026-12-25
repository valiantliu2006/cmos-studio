* 两级米勒运放 —— cmos-studio 示例
* 第一级：差分对 M1/M2 + 电流镜负载 M3/M4，尾电流 ISS
* 第二级：共源 M6 + 电流源负载 M7；CC（串 RZ）是米勒补偿
* tune 标出的量是可调变量；.goals 是设计目标；数值的写法与 SPICE 一致（meg = 兆，m = 毫）
* 目标名可以带单位：power_mw、gbw_mhz、cl_settle_ns ……（指标本身是 power_uw、gbw_hz，会自动换算）

.process textbook18

.param iss=100u  tune min=20u max=400u unit=A
.param cc=1p     tune min=0.2p max=5p unit=F
.param rz=0      tune min=0 max=5k log=false unit=ohm
.param vb2=0.74  tune min=0.55 max=1.1 log=false unit=V
.param win=20u   tune min=5u max=100u unit=m
.param lin=1u    tune min=0.5u max=3u unit=m
.param wm=40u    tune min=10u max=200u unit=m
.param lm=1u     tune min=0.5u max=3u unit=m
.param w6=200u   tune min=50u max=1m unit=m
.param l6=1u     tune min=0.5u max=3u unit=m
.param w7=90u    tune min=20u max=500u unit=m
.param l7=1u     tune min=0.5u max=3u unit=m

VDD vdd 0 1.8
VINP inp 0 0.9 AC=1
VINN inn 0 0.9 AC=1
VB2 vb2 0 {vb2}
ISS tail 0 {iss}
M1 n1 inp tail 0 NMOS W={win} L={lin}
M2 n2 inn tail 0 NMOS W={win} L={lin}
M3 n1 n1 vdd vdd PMOS W={wm} L={lm}
M4 n2 n1 vdd vdd PMOS W={wm} L={lm}
M6 out n2 vdd vdd PMOS W={w6} L={l6}
M7 out vb2 0 0 NMOS W={w7} L={l7}
CC out nz {cc}
RZ nz n2 {rz}
CL out 0 2p

.out out
.in VINP VINN

.goals
gain_db >= 60
gbw_hz >= 10meg
pm_deg >= 60
power_mw <= 2
.end
