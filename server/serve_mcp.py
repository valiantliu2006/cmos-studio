"""cmos-studio 的 MCP 服务器（stdio）。

把 cmoslab.api 里的函数暴露成工具，让人工智能助手在聊天里直接调用：
    cmos_status / cmos_help / cmos_describe / cmos_analyze / cmos_sweep / cmos_sweep2 / cmos_sensitivity /
    cmos_optimize / cmos_spectre / cmos_calibrate / cmos_job / cmos_jobs / cmos_panel

普通工具返回 markdown 文本，GUI 观察工具返回 MCP PNG 图像与文本。耗时长的（优化、Spectre、PDK 提取）可以放后台（wait=False），再用 cmos_job 取结果。
工作目录是 ZCode 的工作区（ZCODE_PROJECT_DIR），结果落在 <工作区>/out/cmoslab/。
只用 Python 标准库 + numpy（scipy 可选）；需要虚拟机时才用到 VMware 通道。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("CMOSLAB_OUT", os.path.join(os.environ.get("ZCODE_PROJECT_DIR") or os.getcwd(), "out", "cmoslab"))

try:
    from mcp.server.fastmcp import FastMCP  # noqa: E402
except ImportError as _ex:                                        # 缺依赖时把话说明白，别让宿主只看到“连接已关闭”
    from importlib.metadata import PackageNotFoundError, version
    try:
        installed = version("mcp")
    except PackageNotFoundError:
        installed = "未安装"
    sys.stderr.write(f"cmos-studio 启动失败：需要 MCP Python SDK v1 FastMCP，当前 mcp={installed}（{_ex}）。\n"
                     f"新安装使用已验证的 mcp==1.29.0。若其他插件使用 v2，请为 CMOS Studio 配置独立 Python 环境，不要降级共享环境。\n"
                     f"在专用解释器执行：\n  \"{sys.executable}\" -m pip install \"mcp==1.29.0\"\n")
    sys.exit(1)

from cmoslab import api  # noqa: E402
from cmoslab import display as DISPLAY

mcp = FastMCP(
    "cmos-studio",
    instructions=(
        "CMOS 电路设计与调参工具流：读网表、分析（直流→小信号→交流/零极点/环路/噪声/阶跃/摆幅）、扫描、灵敏度、"
        "迭代调参，并可导出到虚拟机里的 Cadence Spectre 复核。先调用 cmos_help(topic='workflow') 看用法。启动实时工具或生成面板后，若返回 CMOS_DISPLAY_OPEN，立即用 ZCode Browser Use 打开或复用该工作台标签页（右侧面板自动展开），确认显示后再继续；勿只输出链接。"
    ),
)


def _num(x):
    """数字可以带 SPICE 单位后缀（"10u"、"1meg"）。"""
    if isinstance(x, str):
        from cmoslab.units import parse_value
        return parse_value(x)
    return x


def _bounds(b):
    if not b:
        return None
    return {k: [_num(v[0]), _num(v[1])] for k, v in b.items()}


# ---------------------------------------------------------------- 帮助
@mcp.tool()
def cmos_help(topic: str = "workflow") -> str:
    """使用说明与公式速查。topic：workflow（工作流与各工具用法）/ netlist（网表语法）/ metrics（指标名与单位）/
    goals（目标与约束）/ spectre（Spectre 复核）/ analysis（电路分析方法）/ formulas（CMOS 参数与公式总结）/
    devices（MOS 参数：W/L、Cox、Cgd、gm、gmb、ro …）/ stages（各类电路连接方式：五种管子角色、级联结构）/ schematic（电路图绘制与验收）/ virtuoso-gui（实时界面与聊天控制）/ tuning（实时调参与共享配置）。"""
    base = ROOT / "skills" / "cmos-studio" / "references"
    topic = (topic or "workflow").strip().lower()
    alias = {"流程": "workflow", "网表": "netlist", "指标": "metrics", "目标": "goals", "公式": "formulas", "参数": "devices",
             "电路": "stages", "方法": "analysis"}
    topic = alias.get(topic, topic)
    cand = {"workflow": ["workflow.md"], "netlist": ["netlist.md"], "metrics": ["metrics.md"], "goals": ["goals.md"],
            "spectre": ["spectre.md"], "analysis": ["analysis.md"], "formulas": ["formulas.md"], "devices": ["devices.md"],
            "stages": ["stages.md"], "schematic": ["schematic.md"], "virtuoso-gui": ["virtuoso-gui.md"], "tuning": ["tuning.md"], "display": ["display.md"]}.get(topic)
    if not cand:
        return (f"没有 topic={topic!r}。可选：workflow、netlist、metrics、goals、spectre、analysis、formulas、devices、stages、schematic、virtuoso-gui、tuning、display。")
    for fn in cand:
        p = base / fn
        if p.is_file():
            return p.read_text(encoding="utf-8")
    return f"参考文档 {cand[0]} 还没写；先用 cmos_status 看环境，再按 workflow 的顺序调用。"


@mcp.tool()
def cmos_status() -> str:
    """环境自检：插件位置、工作区、可用工艺卡、示例网表、虚拟机通道（不显示密码）。任何任务开始前先调用一次。"""
    return api.status()["text"]


# ---------------------------------------------------------------- 网表与分析
@mcp.tool()
def cmos_describe(path: str | None = None, text: str | None = None, process: str | None = None) -> str:
    """读懂网表：工艺、可调变量（范围、对数/线性、是否锁定）、输入输出、目标、元件列表。
    path 相对工作区（插件的 examples/ 里的名字也行）；或直接给网表正文 text。process 覆盖网表里的 .process。"""
    return api.describe(path, text, process)["text"]


@mcp.tool()
def cmos_analyze(path: str | None = None, text: str | None = None, values: dict | None = None, process: str | None = None,
                 bias_windows: bool = False) -> str:
    """完整分析一组参数：直流工作点、器件小信号参数（gm/gds/gmb/电容）、开环增益/GBW/极点/零点、环路 PM/GM、
    闭环带宽/ζ/阶跃、噪声、输出摆幅、输入共模范围、拓扑识别 + 手算公式。values 里给的参数覆盖网表默认值
    （例如 {"cc": "2p", "rz": "1k"}，值可以带单位）。bias_windows=True 时附带每个偏置电压的可调窗口。"""
    return api.analyze(path, text, values, process, bias_windows=bias_windows)["text"]


@mcp.tool()
def cmos_sweep(path: str | None = None, text: str | None = None, variable: str = "", lo: str | float = 0, hi: str | float = 0,
               n: int = 21, log: bool | None = None, values: dict | None = None, process: str | None = None, full: bool = False,
               metrics: list[str] | None = None) -> str:
    """扫一个变量（其余固定），看指标怎么变，并给出每个指标的最优点。lo/hi 可以带单位（"0.3p"）。
    metrics 默认 gain_db、gbw_hz、pm_deg、power_uw、margin_min_mv；full=True 每点做完整分析（含噪声、阶跃）。"""
    if not variable:
        return "出错：要指定扫哪个变量（variable）。可选的变量见 cmos_describe。"
    return api.sweep(path, text, variable=variable, lo=_num(lo), hi=_num(hi), n=n, log=log, values=values, process=process,
                     full=full, metrics=tuple(metrics) if metrics else ("gain_db", "gbw_hz", "pm_deg", "power_uw", "margin_min_mv"))["text"]


@mcp.tool()
def cmos_sweep2(path: str | None = None, text: str | None = None, var1: str = "", var2: str = "", lo1: str | float = 0,
                hi1: str | float = 0, lo2: str | float = 0, hi2: str | float = 0, n: int = 9, metric: str = "pm_deg",
                values: dict | None = None, process: str | None = None) -> str:
    """两个变量的网格，记录一个指标：看“哪个区域有解”，给粗扫描定范围。"""
    return api.sweep2(path, text, var1=var1, var2=var2, lo1=_num(lo1), hi1=_num(hi1), lo2=_num(lo2), hi2=_num(hi2), n=n,
                      metric=metric, values=values, process=process)["text"]


@mcp.tool()
def cmos_sensitivity(path: str | None = None, text: str | None = None, values: dict | None = None, process: str | None = None,
                     names: list[str] | None = None, metrics: list[str] | None = None) -> str:
    """大信号偏置与小信号的相互影响（都在当前工作点上算）：每只管子 gm/gds 对 Vgs/Vds/Vsb 的灵敏度、
    节点电压对偏置源的灵敏度、直流增益对每只管子 gm/gds 的弹性、各指标对设计变量的灵敏度、偏置窗口。
    用来回答“为什么增益不够 / 相位裕度对谁最敏感 / 把哪个偏置调哪里”。"""
    return api.sensitivity(path, text, values, process, names=names, metrics=tuple(metrics) if metrics else None)["text"]


# ---------------------------------------------------------------- 优化
@mcp.tool()
def cmos_optimize(path: str | None = None, text: str | None = None, goals: list[str] | None = None,
                  variables: list[str] | None = None, bounds: dict | None = None, values: dict | None = None,
                  locked: list[str] | None = None, n_scan: int = 200, n_seeds: int = 3, max_iter: int = 40,
                  time_budget: float = 120.0, process: str | None = None, seed: int = 0, wait: bool = False) -> str:
    """迭代调参：拉丁超立方粗扫描（丢掉不可行点、统计失败原因）→ 偏置自愈 → 从最好的几个起点做 LM 迭代。

    goals 如 ["pm_deg >= 60", "gain_db >= 60", "power_mw <= 2"]（指标名可带单位，覆盖网表里的 .goals）；
    variables 只优化这些变量；bounds={"w6": ["50u", "1m"]} 改范围；values 设定/固定其他参数的值；
    locked 里的是用户要求固定的变量，优化器不动它们。默认放后台跑（wait=False），立刻返回任务号，
    稍后用 cmos_job 取结果；wait=True 就一直等到跑完（受 time_budget 限制，默认 120 s）。"""
    def run():
        return api.optimize(path, text, goals=goals, variables=variables, bounds=_bounds(bounds), values=values, n_scan=int(n_scan),
                            n_seeds=int(n_seeds), max_iter=int(max_iter), time_budget=float(time_budget), process=process,
                            seed=int(seed), locked=locked)

    if wait:
        return run()["text"]
    return api.start_job("optimize", run)["text"]


# ---------------------------------------------------------------- Spectre
@mcp.tool()
def cmos_spectre(path: str | None = None, text: str | None = None, values: dict | None = None, process: str | None = None,
                 models: str = "auto", closed: bool = True, analyses: list[str] | None = None, tran_ns: float = 200.0,
                 wait: bool = True) -> str:
    """导出 Spectre 网表，放到本机 VMware 里的 Cadence Spectre 跑（普通账号），取回结果与引擎逐项对照：
    直流节点/器件参数、开环 A(s)、环路增益与 PM/GM、闭环 H(s)、噪声、阶跃。models="smic" 用 PDK 的 n18/p18（真实器件），
    "level1" 用引擎的一级模型（只验证数值方法）；auto 按工艺卡选。虚拟机没开会按需无界面启动（约 1 分钟）。"""
    an = tuple(a.strip().lower() for a in analyses) if analyses else ("dc", "ac", "stb", "noise", "tran")
    fn = lambda: api.spectre(path, text, values, process, models=models, closed=closed, analyses=an, tran_ns=float(tran_ns))  # noqa: E731
    if wait:
        return fn()["text"]
    return api.start_job("spectre", fn)["text"]


@mcp.tool()
def cmos_calibrate(types: list[str] | None = None, jobs: int = 4, wait: bool = False) -> str:
    """用虚拟机里的 Spectre 跑一批单管，把 PDK 模型（n18/p18）拟合成引擎工艺卡 process/smic018_tt.json。约 4 分钟。
    一般不用重跑；只有 PDK 或工艺角变了才需要。默认放后台。"""
    t = tuple(x.strip().lower() for x in types) if types else ("nmos", "pmos")
    if wait:
        return api.calibrate(t, int(jobs))["text"]
    return api.start_job("calibrate", api.calibrate, t, int(jobs))["text"]


# ---------------------------------------------------------------- 步进循环与浮窗
@mcp.tool()
def cmos_loop_reset(path: str | None = None, text: str | None = None, goals: list[str] | None = None, values: dict | None = None,
                    locked: list[str] | None = None, bounds: dict | None = None, process: str | None = None, note: str = "") -> str:
    """开一个步进设计循环：目标（如 ["pm_deg >= 65"]）、锁定变量、范围、起点写进循环历史；随后用 cmos_iterate 一步步走。"""
    return api.loop_reset(path, text, goals, values, locked, _bounds(bounds), process, note)["text"]


@mcp.tool()
def cmos_iterate(path: str | None = None, text: str | None = None, goals: list[str] | None = None, values: dict | None = None,
                 locked: list[str] | None = None, bounds: dict | None = None, apply: bool = False, step: float = 0.15,
                 process: str | None = None, note: str = "", fast: bool = False) -> str:
    """循环的一步：分析当前数值 → 判定目标 → 按灵敏度给出下一组建议数值。values 缺省沿用上一轮；
    apply=true 直接采纳建议作为当前值；step 是归一化步长（0.1 稳妥、0.2 激进）。每步都会写进实时浮窗的历史。"""
    return api.iterate(path, text, goals, values, locked, _bounds(bounds), apply, step, process, note, fast)["text"]


@mcp.tool()
def cmos_loop_server(action: str = "start") -> str:
    """浮窗服务：action=start 起 localhost 服务（返回 loop.html 的 URL，浏览器打开即实时浮窗，每 1 s 刷新）；stop 停止。"""
    return api.loop_server(action)["text"]


# ---------------------------------------------------------------- 工作台显示
def _display_handoff(view):
    try:
        return DISPLAY.handoff(view)
    except Exception:
        return "\n统一窗口未能启动；现有任务/结果未受影响，请使用原直接 URL 或文件。\n"


@mcp.tool()
def cmos_display(action: str = "open", view: str = "auto") -> str:
    """打开/查询/关闭统一显示窗口。open 仅启动本地空工作台或切到活跃画面，不开启虚拟机、不开始仿真。
    view=auto/home/tuning/virtuoso/report；open 时请立即用 ZCode Browser Use 打开/复用返回的 URL。
    close 只停止统一展示服务，不结束 Virtuoso 或调参。status 仅查看，不抢占窗口。"""
    try:
        if action == "open":
            return DISPLAY.handoff(view, force=True)
        return _json.dumps(DISPLAY.control(action, view), ensure_ascii=False)
    except Exception as ex:
        return f"工作台未完成：{ex}"


# ---------------------------------------------------------------- 实时交互调参
from cmoslab import tuning as TUNE
import json as _json

@mcp.tool()
def cmos_tune_start(path: str | None = None, text: str | None = None, goals: dict | list[str] | None = None,
                    values: dict | None = None, locked: list[str] | None = None, bounds: dict | None = None,
                    process: str | None = None, run: bool = True, n_scan: int = 60,
                    n_seeds: int = 2, max_iter: int = 20, time_budget: float = 120.0) -> str:
    """创建实时调参工作台，返回本地 URL（在 ZCode 内置浏览器打开）和配置版本。
    默认后台连续运行真实粗扫描/LM 优化。目标可为列表或结构化字典，
    如 {"gain_db":{"op":"min","value":60},"pm_deg":{"op":"range","lo":60,"hi":80}}。
    locked 固定参数；bounds 为下限上限；run=false 仅初始化，等待编辑。"""
    try:
        data = TUNE.start(path,text,goals,values,locked,bounds,process,run,
                          n_scan=n_scan,n_seeds=n_seeds,max_iter=max_iter,time_budget=time_budget)
        return "直接调参 URL（备用）："+data["url"]+"\n"+_json.dumps(data,ensure_ascii=False)+_display_handoff("tuning")
    except Exception as ex:
        return f"调参未启动：{ex}"


@mcp.tool()
def cmos_tune_edit(revision: int, goals: dict | None = None, parameters: dict | None = None) -> str:
    """AI 与用户共用配置。先 cmos_tune_control(status) 取 revision，再原子修改。
    goals：指标名 → {op:min/max/target,value,weight} 或 {op:range,lo,hi,weight}；null 删除。
    parameters：参数名 → {value,lo,hi,locked} 的部分字段；锁定值、范围与目标均严格生效。
    用户显式锁定/指定的值不擅自改变；运行中修改会在安全计算边界重启新版本。"""
    try:
        return _json.dumps(TUNE.current().edit(revision,goals,parameters,actor="AI"),ensure_ascii=False)
    except Exception as ex:
        return f"调参编辑未应用：{ex}"


@mcp.tool()
def cmos_tune_control(action: str = "status") -> str:
    """查询/运行/暂停/停止当前工作台（status/run/pause/stop）。
    status 返回最新测量、可行最优、目标、配置版本和结果 JSON 路径。暂停不是杀进程；等待当前分析安全退出。"""
    try:
        return _json.dumps(TUNE.control(action),ensure_ascii=False)
    except Exception as ex:
        return f"调参控制未完成：{ex}"


# ---------------------------------------------------------------- 虚拟机查看与操作
@mcp.tool()
def cmos_vm(action: str = "status", command: str = "") -> str:
    """查看与操作 VMware 里的 Cadence 虚拟机。action：status（状态）/ start（无界面启动）/ screenshot（客户机截屏拉回本地，
    助手直接查看图片）/ exec（执行一段 shell 并返回输出）/ ocean（跑一段 OCEAN 脚本）/ view（生成自动刷新的 vmview.html）。
    只用普通账号，只在插件目录下写文件，不自动关机。GUI 鼠标键盘级操作用 cmos_gui_control / cmos_gui_observe / cmos_gui_input。"""
    return api.vm(action, command)["text"]


# ---------------------------------------------------------------- Virtuoso GUI (opt-in, scoped to current MCP server)
from cmoslab import virtuoso_gui as VGUI
from mcp.types import TextContent

@mcp.tool()
def cmos_gui_control(action: str = "status", interval: float = 3.0) -> str:
    """启动/查询/停止 Virtuoso 实时界面：start 返回只读 localhost URL（用 ZCode 内置浏览器打开）；
    status 查询状态，stop 停止刷新并清理临时截屏，不退出 Virtuoso/VM。
    interval 为截图间隔（秒，2~30，实际刷新受 vmrun 延迟限制）。
    必须先登录已运行的普通用户 X11 桌面；本工具不自动开机、提权或安装依赖。"""
    try:
        result = VGUI.control(action, interval)
        return result + (_display_handoff("virtuoso") if action == "start" else "")
    except VGUI.GuiError as ex:
        return f"GUI 未完成：{ex}"
    except Exception:
        return "GUI 通道失败：检查 VMware、cadence.local.json 与图形会话。"


@mcp.tool()
def cmos_gui_observe():
    """获取当前 Virtuoso/VM 桌面 PNG（实际 MCP 图像）与一次性 frame_id。
    以原始截图像素为坐标，观察后再使用 cmos_gui_input，不能猜测 UI 状态。"""
    try:
        return VGUI.image_content(VGUI.current().observe())
    except VGUI.GuiError as ex:
        return [TextContent(type="text", text=f"GUI 未完成：{ex}")]


@mcp.tool()
def cmos_gui_input(frame_id: str, action: str, x: int | None = None, y: int | None = None,
                   x2: int | None = None, y2: int | None = None, button: int = 1,
                   key: str = "", text: str = "", scroll: int = 0):
    """引用最新 frame_id 在客户机 X11 执行一个操作，再返回最新 PNG 与下一次 frame_id。
    action=move/click/double_click/drag/scroll/key/text；x,y 为像素，drag 另给 x2,y2，
    button=1/2/3，scroll=正数向上/负数向下，key=Escape/Return/ctrl+s 等单个组合键，
    text=可打印 ASCII（回车单独发送）。截图内容变化/过期/不同窗口时拒绝输入，观察后再决定。
    不接受 shell，不自动重复输入。仅执行用户授权的 Virtuoso 任务。"""
    try:
        session=VGUI.current()
        with session.lock:
            if getattr(session,"cursor_wire_state",None) is not None or getattr(session,"cursor_edit_state",None) is not None:
                raise VGUI.GuiError("原生规划操作进行中；先完成并目视确认，或停止GUI会话后检查。")
            return VGUI.image_content(session.input(
                frame_id, action, x=x, y=y, x2=x2, y2=y2, button=button,
                key=key, text=text, scroll=scroll))
    except VGUI.GuiError as ex:
        return [TextContent(type="text", text=f"GUI 未完成：{ex}")]


@mcp.tool()
def cmos_cursor_wire_plan(width: int, height: int, target_title: str, target_cell: str,
                          source_cell: str, canvas: list[int], wire_control: list[int],
                          points: list[list[int]]) -> dict:
    """实验功能：从实际 Virtuoso 工作副本截图中标定薄线控件与正交折点，生成只读鼠标计划。
    坐标必须来自当前截图；不能用逻辑 SVG 或推测坐标。不会自动写入或保存。"""
    from cmoslab.native_cursor import plan
    return plan(width,height,target_title,target_cell,source_cell,canvas,wire_control,points)


@mcp.tool()
def cmos_cursor_wire_step(frame_id: str, plan: dict, index: int, observed_mode: str,
                          confirm_work_copy: bool = False, confirm_points_still_aligned: bool = False):
    """实验功能：仅一次实际鼠标左击；每次须观察当前工作副本、端子和画布位置。
    第0步观察 Thin Wire 控件可见，mode=thin_wire_control_visible；下一步须实际处于画线模式，
    mode=thin_wire_active。任何错误停止，不重放，不保存。返回实际截图而非电气通过声明。"""
    from cmoslab.native_cursor import step
    try:
        return VGUI.image_content(step(VGUI.current(),frame_id,plan,index,observed_mode,
                                       confirm_work_copy,confirm_points_still_aligned))
    except VGUI.GuiError as ex:
        return [TextContent(type="text",text=f"GUI 未完成：{ex}")]


@mcp.tool()
def cmos_cursor_wire_finish(frame_id: str, plan: dict, electrical_review: str) -> dict:
    """结束控制器中的单线步骤；必须从最后截图核对，传 VISUALLY_INSPECTED_NOT_NETLIST_VERIFIED。
    此工具不点击、保存、Check & Save 或声明电气正确。"""
    from cmoslab.native_cursor import finish
    return finish(VGUI.current(),plan,frame_id,electrical_review)


@mcp.tool()
def cmos_cursor_edit_plan(source:dict,expected_source_sha256:str,target:dict,target_title:str,
                          width:int,height:int,canvas:list[int],operation:str,instance:str,
                          geometry:dict,terminal:str|None=None)->dict:
    """实验功能：只允许现有原捕获实例移动、确认过的 Add Instance 预览放置、实际网名放置。
    source为r5真实只读捕获编译的source_snapshot，坐标来自实机截图，不是SVG。移动geometry={control,anchor,drop}；
    放置geometry={drop}（先用原生控件确认完整master/instance/params）；网名geometry={dialog_title,dialog_rect,field,accept,wire}，
    先观察已打开的网名对话框，填写原图instance+真实terminal名。每步需确认，无自动保存。"""
    from cmoslab.native_edit_cursor import plan
    return plan(source,expected_source_sha256,target,target_title,width,height,canvas,operation,instance,geometry,terminal)


@mcp.tool()
def cmos_cursor_edit_step(frame_id:str,plan:dict,index:int,observed_mode:str,
                          confirm_work_copy:bool=False,confirm_observed_geometry:bool=False,confirm_identity:bool=False):
    """根据确定计划只执行一个原生控件点击或源网名键入，逐步观察实际图片，错误停，不重放/保存。"""
    from cmoslab.native_edit_cursor import step
    try:
        return VGUI.image_content(step(VGUI.current(),frame_id,plan,index,observed_mode,
                      confirm_work_copy,confirm_observed_geometry,confirm_identity))
    except VGUI.GuiError as ex:
        return [TextContent(type="text",text=f"GUI 未完成：{ex}")]


@mcp.tool()
def cmos_cursor_edit_finish(frame_id:str,plan:dict,review:str)->dict:
    """仅目视结束步骤，review=VISUALLY_INSPECTED_NOT_NETLIST_VERIFIED；要求最后独立工作副本新观察。"""
    from cmoslab.native_edit_cursor import finish
    return finish(VGUI.current(),plan,frame_id,review)


# ---------------------------------------------------------------- 后台任务
@mcp.tool()
def cmos_job(job_id: str) -> str:
    """查后台任务（cmos_optimize / cmos_spectre / cmos_calibrate 用 wait=False 启动的）：还在跑就稍等再查，跑完给出完整结果。"""
    return api.job(job_id)["text"]


@mcp.tool()
def cmos_jobs() -> str:
    """列出当前的后台任务。"""
    js = api.job_list()
    if not js:
        return "没有后台任务。"
    return "\n".join(f"{j['id']}  {j['kind']:<10} {j['status']:<8} 已用 {j['elapsed']:.0f} s" for j in js)


# ---------------------------------------------------------------- 面板
try:
    from cmoslab import panel as PANEL

    @mcp.tool()
    def cmos_panel(out_dir: str = "", source: str = "latest", title: str = "") -> str:
        """生成智能展示面板（自包含 HTML：电路图、器件表、波特图、零极点、阶跃、噪声、扫描、迭代轨迹）。
        out_dir 是面板文件要放到的目录（内嵌显示时用会话的 visualizations 目录）；source 取 latest / analysis /
        optimize / sweep / sensitivity / spectre，或某个结果 json 的路径。返回文件路径、引用方式及电路图布线验收结果。"""
        r = PANEL.build(out_dir or api.out_dir(), source=source, title=title)
        if r["ok"]:
            try:
                # Exact generated page from successful PANEL.build, not user-supplied path.
                DISPLAY.publish_report(Path(r["files"]["page"]).read_bytes())
            except Exception:
                return r["text"] + "\n统一报告预览未能启动；已生成报告仍可独立打开。"
            return r["text"] + _display_handoff("report")
        return r["text"]
except ImportError:                                              # 面板模块还没装上就不注册这个工具
    pass


# ---------------------------------------------------------------- Conservative layout planning
@mcp.tool()
def cmos_layout_plan(spec: dict, output_name: str = "layout_preview") -> str:
    """Plan a label-connected, crossing-free schematic view from verified device pins.

    spec: {"devices":[{"name":"M1","kind":"nmos","pins":{"d":"out","g":"in","s":"0","b":"0"}}],
           "ports":{"inputs":["in"],"outputs":["out"],"power":["vdd"],"ground":["0"]}}
    Pass explicit stages [{id,devices,inputs,outputs}] for validated orthogonal geometry, per-device height optimization, and same-engine before/after review.html. Without stages returns an abstract all-label diagram. Does NOT generate physical layout or execute Virtuoso, DRC, LVS or PEX.
    """
    import json
    import re
    if "stages" in spec:
        from cmoslab.stage_render import export
    else:
        from cmoslab.layout_planner import export
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", output_name):
        return "Invalid output_name: use only letters, digits, _ or - (max 64)"
    base = Path(os.environ["CMOSLAB_OUT"]).resolve() / "layout_plans" / output_name
    try:
        if base.exists() or base.is_symlink():
            raise ValueError("Preview already exists; choose a new output_name")
        # Reserve fresh output directory atomically; never overwrite an older result.
        base.mkdir(parents=True,exist_ok=False)
        return json.dumps(export(spec, base), ensure_ascii=False, indent=2)
    except (ValueError, TypeError, KeyError, OSError) as ex:
        return f"Layout planning rejected input: {ex}"


@mcp.tool()
def cmos_netlist_drawing_prepare(netlist: str, model_types: dict, ports: dict) -> str:
    """First freeze a candidate netlist internally after the design reasoning.
    Strict flat SPICE M/R/C/L/V/I or one isolated .subckt only, four explicit MOS pins, literal values,
    no guessed model polarity, no ignored directives. Give explicit input,
    output, power and ground names. Check entire source and use returned digest
    in cmos_confirmed_netlist_draw; no stage descriptions needed.
    Preparation verifies syntax and pin identity, not actual performance.
    """
    import json
    from cmoslab.confirmed_draw import prepare
    try:
        return json.dumps(prepare(netlist,model_types,ports),ensure_ascii=False,indent=2)
    except (ValueError,TypeError,KeyError) as ex:
        return f"Netlist preparation rejected: {ex}"


@mcp.tool()
def cmos_confirmed_netlist_draw(netlist: str, model_types: dict, ports: dict,
                                expected_source_sha256: str,
                                output_name: str = "confirmed_schematic") -> str:
    """Automatically draw the exact confirmed flat SPICE netlist.
    Returns logical circuit geometry and an editable native Xschem .sch using
    standard device symbols; if Xschem is installed it runs independent
    SPICE readback with exact D/G/S/B, model, param and port comparison.
    No manual stage partition or hand-written drawing spec. Does not create
    a Virtuoso OA cell or PDK mapping, simulate, or run DRC/LVS/PEX.
    If any readback is FAILED, do not treat the output as accepted.
    """
    import json
    import re
    from cmoslab.confirmed_draw import build
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",output_name):
        return "Invalid output_name"
    dst=Path(os.environ["CMOSLAB_OUT"]).resolve()/"confirmed_drawings"/output_name
    try:
        return json.dumps(build(netlist,model_types,ports,expected_source_sha256,dst),
                          ensure_ascii=False,indent=2)
    except (ValueError,TypeError,KeyError,OSError) as ex:
        return f"Confirmed netlist drawing rejected: {ex}"


@mcp.tool()
def cmos_spicein_stage_guest(output_name: str, expected_source_sha256: str) -> str:
    """Stage ONLY the confirmed SPICE In import files to an already-running
    configured VMware guest (ordinary user, fresh directory). Does not run
    SpiceIn, create OA, guess PDK mapping or click the GUI. Use actual native
    File > Import > SPICE form with verified device mappings, fresh target,
    then read back and compare before accepting. No original cell edits.
    """
    import json
    import re
    from cmoslab.confirmed_draw import prepare
    from cmoslab.spicein_handoff import stage_guest
    from cmoslab.vmware import Vmware, VmError
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",output_name):
        return "Invalid output_name"
    base=Path(os.environ["CMOSLAB_OUT"]).resolve()/"confirmed_drawings"
    dst=base/output_name
    try:
        if dst.is_symlink() or not dst.resolve().is_relative_to(base.resolve()):
            raise ValueError("Unsafe drawing path")
        f=dst/"confirmed_source.json"
        if f.is_symlink():raise ValueError("Unsafe source file")
        data=json.loads(f.read_text(encoding="utf-8"))
        frozen=prepare(**data["source"])
        if frozen!=data or frozen["source_sha256"]!=expected_source_sha256:
            raise ValueError("Confirmed source digest mismatch")
        return json.dumps(stage_guest(Vmware(),frozen,dst/"confirmed.spi",dst/"mapping_request.json"),
                          ensure_ascii=False,indent=2)
    except (ValueError,TypeError,KeyError,OSError,VmError) as ex:
        return f"SpiceIn staging rejected: {ex}"


@mcp.tool()
def cmos_hierarchy_prepare(netlist: str, model_types: dict, ports: dict, top: str,
                           port_directions: dict, unresolved_symbols: list[str] | None = None) -> str:
    """Freeze a complete explicitly selected .SUBCKT hierarchy internally.
    Exact child pin order and scoped PARAMS defaults/overrides are checked.
    Give explicit I/O/B directions for each reachable cell; do not ask the
    user for layout JSON. Unsupported syntax or unbound values are rejected.
    Explicit unresolved symbols permit reference-only drawings, never native import.
    """
    import json
    from cmoslab.hierarchical_draw import prepare
    try:return json.dumps(prepare(netlist,model_types,ports,top,port_directions,unresolved_symbols or []),ensure_ascii=False,indent=2)
    except (ValueError,TypeError,KeyError) as ex:return f"Hierarchy preparation rejected: {ex}"


@mcp.tool()
def cmos_hierarchy_draw(netlist: str, model_types: dict, ports: dict, top: str,
                        port_directions: dict, expected_source_sha256: str,
                        output_name: str = "confirmed_hierarchy", unresolved_symbols: list[str] | None = None) -> str:
    """Draw a frozen hierarchy, with original selected hierarchy for native
    SpiceIn, independent expanded Xschem preview, plus editable hierarchical Xschem cells and actual native hierarchy readback if installed.
    Scope and path map are explicit. No original cell changes or performance claim.
    """
    import json,re
    from cmoslab.hierarchical_draw import build
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",output_name):return "Invalid output_name"
    dst=Path(os.environ["CMOSLAB_OUT"]).resolve()/"confirmed_hierarchies"/output_name
    try:return json.dumps(build(netlist,model_types,ports,top,port_directions,expected_source_sha256,dst,unresolved_symbols or []),ensure_ascii=False,indent=2)
    except (ValueError,TypeError,KeyError,OSError) as ex:return f"Hierarchy drawing rejected: {ex}"


def _load_confirmed_hierarchy(output_name,expected_source_sha256):
    import json,re
    from cmoslab.hierarchical_draw import prepare
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",output_name):raise ValueError("Invalid output_name")
    base=Path(os.environ["CMOSLAB_OUT"]).resolve()/"confirmed_hierarchies";dst=base/output_name
    if dst.is_symlink() or not dst.resolve().is_relative_to(base.resolve()):raise ValueError("Unsafe hierarchy path")
    f=dst/"confirmed_hierarchy.json"
    if f.is_symlink():raise ValueError("Unsafe confirmed source file")
    data=json.loads(f.read_text(encoding="utf-8"));frozen=prepare(**data["source"])
    if frozen!=data or frozen["source_sha256"]!=expected_source_sha256:raise ValueError("Confirmed hierarchy digest mismatch")
    return dst,frozen


@mcp.tool()
def cmos_hierarchy_spicein_stage_guest(output_name: str, expected_source_sha256: str) -> str:
    """Copy the exact frozen hierarchical deck + mapping manifest to a fresh
    guest directory only. Reject unresolved symbolic reference or changed files.
    Native GUI import requires actual mapping and a new disposable library;
    do not import the separate flattened view or overwrite original cells.
    """
    import json
    from cmoslab.hierarchical_draw import stage_guest
    from cmoslab.vmware import Vmware,VmError
    try:
        dst,frozen=_load_confirmed_hierarchy(output_name,expected_source_sha256)
        return json.dumps(stage_guest(Vmware(),frozen,dst/"selected_hierarchy.sp",dst/"mapping_request.json"),ensure_ascii=False,indent=2)
    except (ValueError,TypeError,KeyError,OSError,VmError) as ex:return f"Hierarchy staging rejected: {ex}"


@mcp.tool()
def cmos_hierarchy_compare_spice(output_name: str, expected_source_sha256: str, readback: str) -> str:
    """Compare actual caller-supplied exported hierarchical SPICE text with
    the originally confirmed graph. Requires exported PININFO for every cell,
    exact port order, all child bindings and primitive pins/values. This alone
    is not proof the text came from Virtuoso or that schCheck ran.
    """
    import json
    from cmoslab.hierarchical_draw import compare_native_spice
    try:
        _,frozen=_load_confirmed_hierarchy(output_name,expected_source_sha256)
        return json.dumps(compare_native_spice(frozen,readback),ensure_ascii=False,indent=2)
    except (ValueError,TypeError,KeyError,OSError) as ex:return f"Hierarchy readback rejected: {ex}"


@mcp.tool()
def cmos_native_schematic_dry_run(source: dict, stages: list[dict], target: dict,
                                  expected_source_sha256: str,
                                  output_name: str = "native_dry_run") -> str:
    """Read-only staging manifest from a complete caller-supplied native export.

    Explicit source cell, native masters and terminal-name/role/net map,
    exact parameters and ports are required. SHA256 freezes the supplied
    snapshot; no live source check, target creation or SKILL execution.
    A separate target cellview is mandatory. Logical coordinates are not OA.
    """
    import json
    import re
    from cmoslab.native_schematic import save
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", output_name):
        return "Invalid output_name: use only letters, digits, _ or - (max 64)"
    base=Path(os.environ["CMOSLAB_OUT"]).resolve()/"native_dry_runs"/output_name
    try:
        if base.exists() or base.is_symlink():
            raise ValueError("Preview already exists; choose a new output_name")
        return json.dumps(save(source,stages,target,expected_source_sha256,base),
                          ensure_ascii=False,indent=2)
    except (ValueError,TypeError,KeyError,OSError) as ex:
        return f"Native dry run rejected: {ex}"


@mcp.tool()
def cmos_native_capture_from_text(capture_text: str, mapping: dict | None = None,
                                  output_name: str = "native_capture") -> str:
    """EXPERIMENTAL: parse an explicitly supplied read-only OA scalar capture.
    No SKILL execution, path reads, VM startup or native writes. With no
    mapping emit normalized capture and unresolved per-master/port template;
    with an explicit complete mapping emit v1 source snapshot and digest.
    Caller-supplied capture provenance/hierarchical netlisting remain unverified.
    """
    import json
    import re
    from cmoslab.native_capture import inspect, compile_snapshot, _write_new
    from cmoslab.native_schematic import digest
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",output_name):
        return "Invalid output_name: use only letters, digits, _ or - (max 64)"
    base=Path(os.environ["CMOSLAB_OUT"]).resolve()/"native_captures"/output_name
    try:
        result=inspect(capture_text.encode("utf-8"))
        snapshot=compile_snapshot(result["capture"],mapping) if mapping is not None else None
        base.mkdir(parents=True,exist_ok=False)
        _write_new(base/"inspection.json",result)
        _write_new(base/"mapping.template.json",result["mapping_template"])
        outcome={"scope":result["scope"],"capture_sha256":result["capture_sha256"],
                 "raw_sha256":result["raw_sha256"],"counts":result["capture"]["counts"],
                 "inspection":str(base/"inspection.json"),
                 "mapping_template":str(base/"mapping.template.json"),
                 "native_write":False,"native_execution":"NOT_RUN"}
        if snapshot is not None:
            payload={"source_snapshot":snapshot,"source_sha256":digest(snapshot),
                     "capture_sha256":result["capture_sha256"]}
            _write_new(base/"source_snapshot.json",payload)
            outcome.update({"snapshot":str(base/"source_snapshot.json"),"source_sha256":payload["source_sha256"]})
        return json.dumps(outcome,ensure_ascii=False,indent=2)
    except (ValueError,TypeError,KeyError,OSError) as ex:
        return f"Native capture rejected: {ex}"


@mcp.tool()
def cmos_physical_plan_preview(spec: dict, technology: dict, placement: dict,
                               ports: list[dict], bounds: list[int],
                               output_name: str = "physical_preview") -> str:
    """EXPERIMENTAL: preview explicit-technology multi-layer metal routing.

    Requires caller-supplied master/pin rectangles, exact parameter mapping,
    DBU/grid, layer rules and via enclosures, placement and boundary pins.
    Missing data is rejected: no inferred foundry rules or native cell write.
    Audit is rectangular geometry connectivity, NOT foundry DRC/LVS/PEX.
    """
    import json
    import re
    from cmoslab.physical_plan import plan, svg, review_html
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", output_name):
        return "Invalid output_name: use only letters, digits, _ or - (max 64)"
    base = Path(os.environ["CMOSLAB_OUT"]).resolve() / "physical_previews" / output_name
    try:
        if base.exists() or base.is_symlink():
            raise ValueError("preview already exists; choose a new output_name")
        args = (spec, technology, placement, ports, bounds)
        result = plan(*args)
        drawing = svg(*args, result)
        payload = json.dumps(result, ensure_ascii=False, indent=2)
        base.mkdir(parents=True, exist_ok=False)
        (base / "physical_plan.json").write_text(payload, encoding="utf-8")
        (base / "metal_preview.svg").write_text(drawing, encoding="utf-8")
        (base / "review.html").write_text(review_html(drawing,result,technology), encoding="utf-8")
        return json.dumps({"scope":result["scope"],"native_write":False,
                           "plan":str(base / "physical_plan.json"),
                           "svg":str(base / "metal_preview.svg"),
                           "review":str(base / "review.html"),
                           "verification":result["verification"]}, ensure_ascii=False, indent=2)
    except (ValueError, TypeError, KeyError, OSError) as ex:
        return f"Physical preview rejected: {ex}"


@mcp.tool()
def cmos_auto_physical_preview(spec: dict, technology: dict, master_choices: dict,
                               port_layers: dict, candidate_budget: int = 5,
                               output_name: str = "auto_physical_preview") -> str:
    """EXPERIMENTAL stage-first placement + metal preview, no native write.

    Explicit technology and legal master variant per device are mandatory:
    master_choices maps each instance to {master, orientations}; port_layers
    maps each nonempty side to a supplied routing layer. The solver places
    real master bbox/ports, preserves parameters, and reserves distinct
    physical power/ground trunks. It evaluates only audited candidates.
    No guessed PDK geometry, native DRC, LVS, PEX, or matching guarantee.
    """
    import json
    import re
    from cmoslab.physical_place import plan, audit_auto
    from cmoslab.physical_plan import svg, review_html
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", output_name):
        return "Invalid output_name: use only letters, digits, _ or - (max 64)"
    base=Path(os.environ["CMOSLAB_OUT"]).resolve()/"physical_previews"/output_name
    try:
        if base.exists() or base.is_symlink():
            raise ValueError("preview already exists; choose a new output_name")
        r=plan(spec,technology,master_choices,port_layers,candidate_budget)
        p=r["physical"]
        if audit_auto(spec,technology,master_choices,port_layers,r)!=p["verification"]:
            raise ValueError("independent auto audit mismatch")
        drawing=svg(spec,technology,r["placement"],r["ports"],r["bounds"],p,r["rail_trunks"])
        payload=json.dumps({"input":spec,"technology":technology,"master_choices":master_choices,
                            "port_layers":port_layers,"result":r},ensure_ascii=False,indent=2)
        report=review_html(drawing,p,technology)
        base.mkdir(parents=True,exist_ok=False)
        (base/"auto_physical_plan.json").write_text(payload,encoding="utf-8")
        (base/"metal_preview.svg").write_text(drawing,encoding="utf-8")
        (base/"review.html").write_text(report,encoding="utf-8")
        return json.dumps({"scope":r["scope"],"native_write":False,"plan":str(base/"auto_physical_plan.json"),
                           "svg":str(base/"metal_preview.svg"),"review":str(base/"review.html"),
                           "verification":p["verification"],"placement_optimization":r["placement_optimization"]},ensure_ascii=False,indent=2)
    except (ValueError,TypeError,KeyError,OSError) as ex:
        return f"Auto physical preview rejected: {ex}"


class _StdoutGuard:
    """stdout 是 JSON-RPC 信道：MCP 只用它的 ``.buffer``，其余任何 write / print 都改道到 stderr。"""

    def __init__(self, real):
        self._real = real

    @property
    def buffer(self):
        return self._real.buffer

    def write(self, s):
        return sys.stderr.write(s)

    def flush(self):
        sys.stderr.flush()

    def reconfigure(self, **kw):
        return None

    def isatty(self):
        return False

    def __getattr__(self, k):
        return getattr(sys.stderr, k)


if __name__ == "__main__":
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout = _StdoutGuard(sys.__stdout__)
    try:
        mcp.run(transport="stdio")
    except KeyboardInterrupt:
        pass


