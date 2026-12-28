"""Conservative Virtuoso wire-tool cursor execution. Pixels are *observed*, not OA units.

No automatic menu inference, bindkey guess, save, or bulk replay.
One verified foreground-frame click per call; geometry is not electrical proof.
"""
from __future__ import annotations
import time
from .native_schematic import digest
from .virtuoso_gui import GuiError,FRAME_MAX_AGE

SCHEMA = "cmos-native-cursor-wire-v1"

def _point(p, w, h):
    if not isinstance(p, (tuple, list)) or len(p) != 2 or any(type(n) is not int for n in p):
        raise GuiError("坐标必须为截图中的两个整数像素")
    if not (0 <= p[0] < w and 0 <= p[1] < h):
        raise GuiError("坐标超出原截图")
    return list(p)

def plan(width, height, target_title, target_cell, source_cell, canvas, wire_control, points):
    if any(type(v) is not int or not 16 <= v <= 16384 for v in (width, height)):
        raise GuiError("需实际截图尺寸")
    for v in (target_title, target_cell, source_cell):
        if not isinstance(v, str) or not v or len(v) > 512 or any(ord(c) < 32 or ord(c)==127 for c in v):
            raise GuiError("需完整、实际的工作副本窗口标题与名称")
    if source_cell == target_cell or target_cell not in target_title or "schematic" not in target_title.lower():
        raise GuiError("仅允许已明确打开的独立 schematic 工作副本")
    if not isinstance(canvas, (list,tuple)) or len(canvas)!=4:
        raise GuiError("需实际画布边界 [left, top, right, bottom]")
    a=_point(canvas[:2],width,height); b=_point(canvas[2:],width,height)
    if b[0]-a[0]<8 or b[1]-a[1]<8:
        raise GuiError("实际画布范围无效")
    def inside(p): return a[0] < p[0] < b[0] and a[1] < p[1] < b[1]
    control=_point(wire_control,width,height)
    if a[0] <= control[0] <= b[0] and a[1] <= control[1] <= b[1]:
        raise GuiError("Wire 控件应在画布外；不得猜图面坐标为按钮")
    if not isinstance(points,(list,tuple)) or not 2 <= len(points) <= 24:
        raise GuiError("每条线 2~24 个经观察确认的折点")
    path=[_point(p,width,height) for p in points]
    if not all(inside(p) for p in path) or len({tuple(p) for p in path})!=len(path):
        raise GuiError("折点必须在实际画布内、互异")
    for p,q in zip(path,path[1:]):
        if (p[0]==q[0]) == (p[1]==q[1]):
            raise GuiError("只支持正交细信号线；不得猜测斜线/重合折点")
    steps=[{"kind":"select_native_thin_wire","point":control}]
    steps.extend({"kind":"start_pin" if i==0 else "end_pin" if i==len(path)-1 else "corner",
                  "point":p} for i,p in enumerate(path))
    result={"schema":SCHEMA,"width":width,"height":height,"target_title":target_title,
            "target_cell":target_cell,"source_cell":source_cell,"canvas":a+b,
            "wire_control":control,"points":path,"steps":steps,
            "native_status":"NOT_RUN","electrical_readback":"NOT_RUN"}
    result["plan_sha256"]=digest(result)
    return result

def verify(obj):
    if not isinstance(obj,dict) or obj.get("schema")!=SCHEMA:
        raise GuiError("不认识的 cursor plan")
    try:
        fresh=plan(*(obj[key] for key in ("width","height","target_title","target_cell",
                                           "source_cell","canvas","wire_control","points")))
    except KeyError:
        raise GuiError("cursor plan 缺字段") from None
    if obj!=fresh:
        raise GuiError("cursor plan 已被修改")
    return fresh

def step(session, frame_id, obj, index, observed_mode, confirm_work_copy=False,
         confirm_points_still_aligned=False):
    """Execute exactly one actual left click through normal observation/guest guard.

    Report uncertainty on exceptions; no automatic retries or UI mode inference.
    """
    p=verify(obj)
    with session.lock:
        if getattr(session,"cursor_edit_state",None) is not None:raise GuiError("原生编辑计划未结束")
        if confirm_work_copy is not True or confirm_points_still_aligned is not True:
            raise GuiError("每一步须观察确认是独立工作副本且坐标仍与当前画面对齐")
        if type(index) is not int or not 0 <= index < len(p["steps"]):
            raise GuiError("无效步骤号")
        state=getattr(session,"cursor_wire_state",None)
        if index==0:
            if state is not None:
                raise GuiError("上一条线尚未核验；先结束会话或完成原计划")
        elif state!=(p["plan_sha256"],index):
            raise GuiError("步骤不连续；禁止跳步或重放")
        required="thin_wire_control_visible" if index==0 else "thin_wire_active"
        if observed_mode != required:
            raise GuiError("必须从截图观察确认实际 Thin Wire 控件/模式")
        obs=session.observed
        if not obs or (obs[1].width,obs[1].height)!=(p["width"],p["height"]):
            raise GuiError("截图尺寸改变；停止并重新校准，不自动重复")
        if obs[1].window_title!=p["target_title"]:
            raise GuiError("实际前台标题不等于独立工作副本；未发送输入")
        pos=p["steps"][index]["point"]
        # Reserve the action before attempting it: uncertain input cannot be replayed.
        session.cursor_wire_state=("UNCERTAIN",index)
        out=session.input(frame_id,"click",x=pos[0],y=pos[1],button=1,
                          expected_window_title=p["target_title"])
        session.cursor_wire_state=((p["plan_sha256"],index+1) if index+1<len(p["steps"])
                                   else ("AWAIT_ELECTRICAL_REVIEW",p["plan_sha256"]))
        return out

def finish(session, obj, frame_id, electrical_review):
    """Release the route only with a fresh observation, not a fabricated pass."""
    p=verify(obj)
    with session.lock:
        if getattr(session,"cursor_wire_state",None)!=("AWAIT_ELECTRICAL_REVIEW",p["plan_sha256"]):
            raise GuiError("点击序列未确认完成")
        if electrical_review!="VISUALLY_INSPECTED_NOT_NETLIST_VERIFIED":
            raise GuiError("必须检查画面；此处不能宣称电气验证通过")
        obs=session.observed
        if not obs or obs[0]!=frame_id or obs[1].window_title!=p["target_title"] or time.monotonic()-obs[2]>FRAME_MAX_AGE:
            raise GuiError("需独立工作副本最后一步新截图")
        # This releases only local controller state. No click, save, schCheck or CAD write.
        session.cursor_wire_state=None
        return {"cursor_steps":"OBSERVED","native_electrical_readback":"NOT_RUN",
                "next":"在实机核对细线、连接点、真实网名及重新导出的网表；未核实不得保存为验收结果。"}
