# CMOS Studio 原始 Virtuoso 电路只读捕获（r5 实验工具）

**状态：本地 Python、数据解析、坐标独立核验与模拟传输已测试；真实 Virtuoso/OA
SKILL 执行仍为 NOT_RUN。** 这是独立的只读工具包，不替换或安装当前
0.7.0 主插件，不包含真实 PDK 或任何凭据，不生成或修改 cellview。

## 先捕获真实源，不再根据截图猜电路

以原来生成波形的 cellview 为准，先在 Virtuoso 中核对精确 library/cell/view。
例如 EXP3 要回到产生原始 `Exp3_divider_2p8G.scs` 成功网表的原电路；
不要把后来重绘的 E3_DIV_clean 误当原电路。先保存自己已经确认的原 cell，
关闭其编辑窗口；本工具不尝试替你保存。虚拟机需已启动，使用已有普通用户
连接配置与已有 guest_dir；不启动、不关机、不修改原工作区配置。

### 1. 在现有 ZCode 项目根目录发起一次测试捕获

将独立 ZIP 解压到一个**新目录**。仍在现有 CMOS Studio 工作区中执行命令，
使用原来能运行插件的 Python。下面的 `<解压目录>` 和库/单元名应替换为
实际值；不要猜库名。输出回执文件必须是新的，父目录先已存在。

```text
python "<解压目录>/run_native_capture.py" guest prepare --library "<原库名>" --cell "<原单元名>" --receipt "native_exp3_receipt.json"
```

工具只在已有 guest_dir 下通过 vmrun 创建随机、权限 700 的新目录及复制
只读脚本；不会调用旧 shell 清理功能，不启动或关机，不操作 GUI，也不运行 SKILL。
结果会给出**一条完整 CIW 表达式**，形如（以下只是结构示例，不要复制虚构库名）：

```text
progn(load("/实际新目录/cmoslab_capture_ro.il") cmosLabROCapture("原库" "原cell" "schematic" "/实际新目录/capture.oa.txt"))
```

### 2. 在 Virtuoso CIW 粘贴上一步返回的实际表达式

确认没有正在编辑的原 cell。脚本显式用 `dbOpenCellViewByType(... "schematic" "r")`
获得只读引用。若 OA 返回已打开的可写/未保存视图，则立即拒绝；不会调用
schCheck、dbSave、dbCreate、dbDelete、schCreateWire、CDF 回调或任意执行数据。
它只写入这个新私有目录内的 capture.oa.txt，检查源 identity、mode、modified
标记与 modifiedCounter，失败时不写 END 完成标记。不得因错误而切换成
append/write 模式。若 CIW 报错，将具体报错保存即可，保留原始设计不动。
SKILL 当场是否可运行是这一步要验证的实际事实。

### 3. 收集捕获文件并核对

```text
python "<解压目录>/run_native_capture.py" guest collect "native_exp3_receipt.json" --out "native_exp3_capture"
```

只从回执指定的随机 guest 目录取固定名称 capture.oa.txt。输出新目录包含：
- 原始 `capture.oa.txt`（如解析失败仍保留，不覆盖）。
- `inspection.json`：源 cellview、捕获数量、源摘要、原净表/器件/参数/坐标、未核验状态。
- `mapping.template.json`：按**精确 master library/cell/view 一次性**填写 kind
  和原 pin→规范角色映射，端口类别要明确；不要求逐管重复填，更不按器件名猜类型。

源可含用户私有 circuit 参数与 PDK master 名称，只在本地或用户授权的私有会话中
处理。**不要上传完整 PDK/许可证/VM/密码或公开项目。** 若需要我继续具体原图，
只要此次捕获文件；若解析失败也可提供 CIW 错误或不完整捕获，不用发全工程。

无 VMware 环境时，直接在已登录的虚拟机里放置 `native/cmoslab_capture_ro.il`，
使用上述 CIW 函数，指定新建私有目录中的新文件。然后可仅在本地解析原始文件：

```text
python "<解压目录>/run_native_capture.py" local inspect "capture.oa.txt" --out "inspection.json"
```

### 4. 仅在映射得到明确确认后生成逻辑预览输入

```text
python "<解压目录>/run_native_capture.py" local compile "native_exp3_capture/capture.oa.txt" "native_exp3_capture/mapping.template.json" --out "native_exp3_snapshot.json"
```

模板必须已填写准确的原 pin 对应及端口类别。新 JSON 内含 0.7.0
`cmos_native_schematic_dry_run` 支持的 source_snapshot 和 source_sha256；
可以结合明确的 stages 和新工作副本目标生成逻辑预览。编译不修改原始电路。
层级切分由实际依赖与用户确定的电路结构决定，不从端子名字擅自重构。

## 具体捕获和独立检查

- 原始 library/cell/view、原实例名、master identity、源和 master 的 userUnits 与 DBUPerUU、
  原 origin/orientation/magnification、bbox，以及每个 master 端口的全部 pin figures，
  同时保存 master-space bbox 和 Cadence 转换的 source-space bbox。
- 独立以整数 DBU 和有理比例复核 8 个标准正交朝向。镜像后旋转，再平移。
  单位不一致、非单位 magnification、坐标不在实际 DBU 格点、变换不一致均拒绝。
  bbox 不等于原生精确 wire 接点，尤其多 pin/multi-fig；下一步原生布线仍需接点规则。
- 原 net、端口名/方向/信号类型；原 instance terminal 与 master terminal 按精确名称配对。
  真实 pin 实例仍纳入原始记录，编译预览时作为外部端口而不是猜成器件。
- 记录存储属性、CDF 当前值/默认值、master 参数，不把默认参数误作空值。
  区分字符串、整数、17 位浮点表示、原始 nil/t；表达式只当字符串，不执行。
  不支持的对象类型、矛盾或缺失参数、缺端/未知 net、重复名、bus/iterated/mosaic、
  未引用 net、显式继承 netExpr/netSet、缺少 pin figure、重复 native port net 不通过。
- 严格受限 UTF-8 字面量解析：只认识 list、quoted string、整数、nil/t；
  无 eval、任意 SKILL 表达式、命令或 reader macro。必须有完整 END 和数量日记。
  源文件摘要与规范化记录摘要分别保存；模板绑定规范化记录摘要。
- 保留原始 cellview、net、term 属性与原 pin 实例数据；别将它们随意写到新工作副本。
  预览 snapshot 是显式端子表示，原生比较仍使用完整 capture。
- 未解析更深层级继承、ADE 变量、配置 view/switch list、PDK callback、Pcell 绑定、
  仿真表达式、实际导线几何、束线与终端多重接触的接线策略；不能把本工具替代上述
  检验，也不能断言电路已等价仿真。检查原始 Spectre 网表与实际波形仍必需。

## 未来作业副本的独立比对

实际重绘后，另一次**只读**捕获候选工作副本；
准备一个仅含目标真实 library/cell/view 的 target_ref.json，指定源 inspection 中的
capture_sha256：

```text
python "<解压目录>/run_native_capture.py" local compare "原/capture.oa.txt" "候选/capture.oa.txt" --source-sha256 "<原 capture_sha256>" --target-ref "target_ref.json" --out "compare.json"
```

严格比较实例及 pin 实例名、原 master、全部已捕获参数/属性、端口/方向、net、
master-local bbox、计数与单位，**只忽略源 cellview identity、原器件 placement 和
源坐标中的 pin bbox 等可变几何**。若输入的目标就是源 cellview、目标 identity 不符、
摘要变更或任一电气字段不一致，拒绝。可能因不必要的元数据变更而保守拒绝；
不应为了通过而忽略真实参数差异。MATCH_CAPTURED_IDENTITIES 只是两份数据
相等，不是 native schCheck/LVS/Spectre/PEX，也不是实际执行事务。

## 所用 API 的核对资料（Cadence 官方技术社区）

以下是 Cadence 工程师及官方技术社区对接口的说明，供实机版本核查；
本脚本为独立实现，并未复制示例，更未在真实 Cadence 运行：

- [只读打开 schematic 与访问 instance/net](https://community.cadence.com/cadence_technology_forums/f/custom-ic-skill/14209/read-and-follow-nets/23764)
- [已打开可写 cellview 时 read 请求可能仍指向原对象](https://community.cadence.com/cadence_technology_forums/f/custom-ic-skill/16978/dbopencellviewbytype-question)
- [读取符号 pin figures 与 dbTransformBBox](https://community.cadence.com/cadence_technology_forums/f/custom-ic-skill/28124/pin-terminal-locations-on-symbol)
- [从实例获得端子净表](https://community.cadence.com/cadence_technology_forums/f/custom-ic-skill/51905/getting-devices-instance-model-terminals-and-nets/1383902)
- [实例存储属性与 CDF/master 默认参数区别](https://community.cadence.com/cadence_technology_forums/f/custom-ic-skill/58049/what-is-the-difference-between-parameters-in-a-layout-instance-stored-in-inst-parameters-cdf-inst-inst-prop/1393990)
- [CDF paramType 与默认值](https://community.cadence.com/cadence_technology_forums/f/custom-ic-skill/51819/cdf-parameter-change/1383692)
- [schematic DBUPerUU 与用户单位](https://community.cadence.com/cadence_technology_forums/f/custom-ic-skill/23568/moving-a-schematic-object-without-loosing-the-connectivity/1314750)
- [复合朝向的镜像与旋转顺序](https://community.cadence.com/cadence_technology_forums/f/custom-ic-skill/41859/bug-in-dbtransformpoint/1361044)
- [识别继承端子及 switch-view 层级限制](https://community.cadence.com/cadence_technology_forums/f/custom-ic-skill/39894/assign-voltage-source-for-inherited-connection/1356148)
- [浮点显式有效数字输出](https://community.cadence.com/cadence_technology_forums/f/custom-ic-skill/41466/displaying-all-the-decimal-digits-of-a-floating-point-number/1359880)

**实际未核验项：** SKILL 编译/执行、真实源读取、真实 VMware 在用户电脑的传输、
目标存在性、真实 OA 接线/参数读回、实际 Spectre、schCheck、DRC、LVS、PEX。
