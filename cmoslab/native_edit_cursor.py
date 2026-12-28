"""Experimental source-bound native cursor operations.

Actual observed pixels, one click/type per new foreground observation. No
automatic dialog search, inferred native pin position, arbitrary key/save,
or claim that a GUI action preserves electrical identity.
"""
from __future__ import annotations
import time
from .native_cursor import _point
from .native_schematic import digest,source_spec,_cell
from .layout_planner import validate as validate_spec
from .virtuoso_gui import GuiError,FRAME_MAX_AGE

SCHEMA="cmos-native-cursor-edit-v1"

def _title(v):
    if not isinstance(v,str) or not v or len(v)>512 or any(ord(c)<32 or ord(c)==127 for c in v):
        raise GuiError("需完整实际前台标题")
    return v

def _rect(v,w,h):
    if not isinstance(v,(list,tuple)) or len(v)!=4:raise GuiError("需实际观察的矩形边界")
    a,b=_point(v[:2],w,h),_point(v[2:],w,h)
    if b[0]-a[0]<8 or b[1]-a[1]<8:raise GuiError("矩形过小")
    return a+b

def _inside(p,r):
    return r[0]<p[0]<r[2] and r[1]<p[1]<r[3]

def plan(source,expected_source_sha256,target,target_title,width,height,canvas,
         operation,instance,geometry,terminal=None):
    """Bind operations to exact source reference; target and geometry remain caller-observed."""
    try:
        if digest(source)!=expected_source_sha256:raise ValueError("source snapshot digest mismatch")
        spec,pins=source_spec(source,[])
        validate_spec(spec)
        dst=_cell(target,"target cell")
        src=_cell(source["source"],"source cell")
    except (ValueError,TypeError,KeyError) as ex:
        raise GuiError("未通过原始只读捕获验证："+str(ex)) from None
    title=_title(target_title)
    if dst["view"]!="schematic" or dst["cell"]==src["cell"] or dst["cell"] not in title or dst["library"] not in title or "schematic" not in title.lower():
        raise GuiError("只能操作独立 schematic 工作副本；不得操作原图")
    if any(type(v) is not int or not 16<=v<=16384 for v in (width,height)):
        raise GuiError("需实际截图尺寸")
    cv=_rect(canvas,width,height)
    entries=[d for d in source["instances"] if d["name"]==instance]
    if len(entries)!=1:raise GuiError("实例必须是捕获原图中确切存在的一项")
    item=entries[0]
    if not isinstance(geometry,dict):raise GuiError("需实际截图坐标字段")
    def keys(expected):
        if set(geometry)!=set(expected):raise GuiError("操作坐标字段必须精确匹配")
    def coord(k,inside=None,rect=cv):
        p=_point(geometry[k],width,height)
        if inside is True and not _inside(p,rect):raise GuiError("操作点须在已观察的区域内")
        if inside is False and rect[0]<=p[0]<=rect[2] and rect[1]<=p[1]<=rect[3]:
            raise GuiError("原生工具控件应位于画布外")
        return p
    def click(mode,p,t=title):
        return {"action":"click","observed_mode":mode,"point":p,"title":t}
    if operation=="move_instance":
        keys(("control","anchor","drop"))
        control,anchor,drop=coord("control",False),coord("anchor",True),coord("drop",True)
        if anchor==drop or terminal is not None:raise GuiError("移动点无效")
        steps=[click("move_control_visible",control),click("move_mode_instance_anchor_confirmed",anchor),
               click("move_preview_expected_instance",drop)]
        ident={"instance":instance,"master":item["master"],"parameters":item["parameters"]}
    elif operation=="place_instance":
        keys(("drop",))
        if terminal is not None:raise GuiError("实例放置不使用端子字段")
        # The Add Instance form is resolved separately through native controls
        # and actual screenshots. This step only places its confirmed preview.
        steps=[click("place_preview_exact_master_instance_params_confirmed_and_target_instance_absent",coord("drop",True))]
        ident={"instance":instance,"master":item["master"],"parameters":item["parameters"]}
    elif operation=="label_wire":
        keys(("dialog_title","dialog_rect","field","accept","wire"))
        chosen=[t for t in item["terminals"] if t["name"]==terminal]
        if len(chosen)!=1:raise GuiError("必须指定原图中确切存在的实例端子")
        net=chosen[0]["net"]
        if not isinstance(net,str) or not 1<=len(net)<=256 or any(not 32<=ord(c)<127 for c in net):
            raise GuiError("当前键入路径仅支持已捕获的可打印 ASCII 网名")
        dialog=_title(geometry["dialog_title"])
        if dialog!=title and not any(v in dialog.lower() for v in ("wire","label","net name","wire name","网名","标签")):
            raise GuiError("需观察确切原生网名对话框标题；不是任意程序的输入框")
        rect=_rect(geometry["dialog_rect"],width,height)
        field,accept=coord("field",True,rect),coord("accept",True,rect)
        if field==accept:raise GuiError("输入框与确认控件须不同")
        # Start in already-observed native wire-name form; do not guess modal
        # coordinates before it opens. Exact name comes from captured net.
        steps=[click("wire_name_form_empty",field,dialog),
               {"action":"text","observed_mode":"wire_name_field_focused_empty","text":net,"title":dialog},
               click("wire_name_exact_text_visible",accept,dialog),
               click("wire_name_placement_active",coord("wire",True))]
        ident={"instance":instance,"terminal":terminal,"net":net}
    else:raise GuiError("仅支持 move_instance / place_instance / label_wire")
    result={"schema":SCHEMA,"source":source,"source_sha256":expected_source_sha256,"target":dst,
            "target_title":title,"width":width,"height":height,"canvas":cv,"operation":operation,
            "instance":instance,"terminal":terminal,"geometry":geometry,"identity":ident,
            "steps":steps,"native_status":"NOT_RUN","electrical_readback":"NOT_RUN"}
    result["plan_sha256"]=digest(result)
    return result

def verify(obj):
    if not isinstance(obj,dict) or obj.get("schema")!=SCHEMA:raise GuiError("无效原生编辑计划")
    try:
        p=plan(obj["source"],obj["source_sha256"],obj["target"],obj["target_title"],
               obj["width"],obj["height"],obj["canvas"],obj["operation"],obj["instance"],obj["geometry"],obj["terminal"])
    except KeyError:raise GuiError("编辑计划缺字段") from None
    if p!=obj:raise GuiError("编辑计划已被修改")
    return p

def step(session,frame_id,obj,index,observed_mode,confirm_work_copy=False,
         confirm_observed_geometry=False,confirm_identity=False):
    p=verify(obj)
    with session.lock:
        if not all(v is True for v in (confirm_work_copy,confirm_observed_geometry,confirm_identity)):
            raise GuiError("每步须观察确认独立工作副本、坐标和原捕获实例/端子/网名")
        if getattr(session,"cursor_wire_state",None) is not None:raise GuiError("前一条画线计划未结束")
        if type(index) is not int or not 0<=index<len(p["steps"]):raise GuiError("步骤无效")
        state=getattr(session,"cursor_edit_state",None)
        if index==0 and state is not None or index!=0 and state!=(p["plan_sha256"],index):
            raise GuiError("前一操作未结束或步骤不连续，禁止重放")
        s=p["steps"][index]
        if observed_mode!=s["observed_mode"]:raise GuiError("必须从截图核对实际原生工具模式")
        obs=session.observed
        if not obs or (obs[1].width,obs[1].height)!=(p["width"],p["height"]) or obs[1].window_title!=s["title"]:
            raise GuiError("实际前台标题或尺寸不符，未发送输入")
        session.cursor_edit_state=("UNCERTAIN",index)
        kw={"expected_window_title":s["title"]}
        if s["action"]=="click":
            kw.update(x=s["point"][0],y=s["point"][1],button=1)
        elif s["action"]=="text":
            kw["text"]=s["text"]
        out=session.input(frame_id,s["action"],**kw)
        session.cursor_edit_state=((p["plan_sha256"],index+1) if index+1<len(p["steps"])
                                   else ("AWAIT_ELECTRICAL_REVIEW",p["plan_sha256"]))
        return out

def finish(session,obj,frame_id,review):
    p=verify(obj)
    with session.lock:
        if getattr(session,"cursor_edit_state",None)!=("AWAIT_ELECTRICAL_REVIEW",p["plan_sha256"]):
            raise GuiError("原生操作步骤未完整确认")
        if review!="VISUALLY_INSPECTED_NOT_NETLIST_VERIFIED":raise GuiError("目视不能代表电气回读")
        obs=session.observed
        if not obs or obs[0]!=frame_id or obs[1].window_title!=p["target_title"] or time.monotonic()-obs[2]>FRAME_MAX_AGE:
            raise GuiError("需独立工作副本的最后一份新观察")
        session.cursor_edit_state=None
        return {"cursor_steps":"OBSERVED","native_electrical_readback":"NOT_RUN",
                "next":"只读重新捕获工作副本并比较全部实例、主模型、参数、端子、网络；未核实不得当作电气通过。"}
