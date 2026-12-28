"""Local, session-scoped display shell. Only a deliberate user request can start a design or tuner.

The shell displays the existing live pages through narrowly routed same-origin
frames. It does not proxy arbitrary URLs, serve arbitrary files, or offer GUI
input. Tuning writes are the same revision-checked Workbench operations.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import os
import secrets
import threading

from . import tuning, virtuoso_gui

PAGE = Path(__file__).with_name("display.html")
_LOCK = threading.RLock()
_WINDOW = None
_REPORT = None
_DESIGN = None
_VIEWS = ("home", "tuning", "virtuoso", "report")
_MAX_POST = 65536


def auto_expand():
    """ZCode userConfig is substituted into the MCP process environment."""
    return os.environ.get("CMOSLAB_AUTO_EXPAND", "true").strip().lower() not in ("false", "0", "no", "off")


def _tuning():
    try:
        w = tuning.current()
        return w if not w.closed and w.server else None
    except tuning.TuneError:
        return None


def _gui():
    try:
        g = virtuoso_gui.current()
        return g if not g.stop_event.is_set() and g.server else None
    except virtuoso_gui.GuiError:
        return None


def _json(obj):
    return json.dumps(tuning.sanitize(obj), ensure_ascii=False, allow_nan=False).encode("utf-8")


class Display:
    def __init__(self):
        self.token = secrets.token_urlsafe(24)
        self.prefix = "/s/" + self.token + "/"
        self.design_lock = threading.Lock()
        self.report = None  # (opaque revision key, generated page bytes)
        self.server = None

    def state(self):
        w, g = _tuning(), _gui()
        with _LOCK:
            report = self.report
            design = _DESIGN if report and _DESIGN and _DESIGN["id"]==report[0] else None
        # IDs pin a frame to a *particular* session, never a replacement with
        # the same optimizer revision. No underlying server URLs are exposed.
        return {
            "tuning": {"id": w.id, "label": "调参工作台"} if w else None,
            "virtuoso": {"id": g.token, "label": "Virtuoso 实时画面"} if g else None,
            "report": {"id": report[0], "label": "分析报告"} if report else None,
            **({"design": {"id":design["id"], "linked":bool(w and w.id==design["session"]),
                          "revision":w.revision if w else None}} if design else {}),
        }

    def start(self):
        display = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def route(self):
                if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                    return None
                path = self.path.split("?", 1)[0]
                return path[len(display.prefix):] if path.startswith(display.prefix) else None

            def reply(self, status, data, mime="application/json", child=False, report=False):
                body = data if isinstance(data, bytes) else _json(data)
                self.send_response(status)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                ancestors = "'self'" if child else "'none'"
                policy = f"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' blob: data:; connect-src 'self'; frame-src 'self'; frame-ancestors {ancestors}; base-uri 'none'; form-action 'none'"
                if report:
                    # Generated report is isolated even when navigated directly
                    # rather than inside the shell's sandboxed iframe.
                    policy = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; frame-ancestors 'self'; base-uri 'none'; form-action 'none'; sandbox allow-scripts"
                self.send_header("Content-Security-Policy", policy)
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def resolve(self, route):
                if route is None:
                    return None, None, None
                pieces = route.split("/")
                if len(pieces) != 3:
                    return None, None, None
                kind, key, endpoint = pieces
                if kind == "tuning":
                    obj = _tuning()
                    if obj and secrets.compare_digest(key, obj.id):
                        return kind, obj, endpoint
                elif kind == "virtuoso":
                    obj = _gui()
                    if obj and secrets.compare_digest(key, obj.token):
                        return kind, obj, endpoint
                elif kind == "report":
                    with _LOCK:
                        obj = display.report
                    if obj and secrets.compare_digest(key, obj[0]):
                        return kind, obj, endpoint
                return None, None, None

            def do_GET(self):
                route = self.route()
                if route == "":
                    return self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
                if route == "state":
                    return self.reply(200, display.state())
                kind, obj, endpoint = self.resolve(route)
                if kind == "tuning":
                    if endpoint == "":
                        return self.reply(200, tuning.PAGE.read_bytes(), "text/html; charset=utf-8", child=True)
                    if endpoint == "state":
                        return self.reply(200, obj.snapshot())
                elif kind == "virtuoso":
                    if endpoint == "":
                        return self.reply(200, virtuoso_gui.PAGE.read_bytes(), "text/html; charset=utf-8", child=True)
                    if endpoint == "state":
                        return self.reply(200, obj.status())
                    if endpoint == "frame.png" and obj.frame:
                        frame = obj.frame
                        if frame:
                            return self.reply(200, frame.png, "image/png")
                elif kind == "report" and endpoint == "":
                    return self.reply(200, obj[1], "text/html; charset=utf-8", child=True, report=True)
                return self.reply(404, {"error": "显示会话未找到或已经更新"})

            def do_POST(self):
                route = self.route()
                kind, obj, endpoint = self.resolve(route)
                if route in ("design","link","redraw"):
                    endpoint = route
                elif kind != "tuning" or endpoint not in ("edit", "run", "pause", "preview"):
                    return self.reply(404, {"error": "无此操作"})
                if (self.headers.get("Origin") != f"http://127.0.0.1:{self.server.server_port}"
                    or self.headers.get("Content-Type", "").split(";")[0] != "application/json"):
                    return self.reply(403, {"error": "仅允许本地同源 JSON 请求"})
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= _MAX_POST:
                        raise tuning.TuneError("请求大小无效")
                    data = json.loads(self.rfile.read(size))
                    if not isinstance(data, dict):
                        raise tuning.TuneError("请求必须为 JSON 对象")
                    if endpoint == "design":
                        # No path, external program, VM or code input via HTTP.
                        from .design import design
                        request = data.get("request")
                        if (set(data)!={"request","search"} or not isinstance(request,str)
                                or not 1<=len(request)<=600 or data["search"] not in ("off","de","lhs")):
                            raise ValueError("请输入不超过 600 字的单个电路要求")
                        if not display.design_lock.acquire(blocking=False):
                            return self.reply(409,{"error":"当前设计仍在生成"})
                        try:
                            result = design(request, search=data["search"])
                            files = result["files"]
                            report = Path(files["index.html"]).read_bytes()
                            with _LOCK:
                                if _WINDOW is not display:
                                    raise ValueError("显示会话已结束")
                                publish_design(result,report)
                                state = {"id":display.report[0], "files":files,
                                         "status":result["check"]["status"]}
                        finally:
                            display.design_lock.release()
                    elif endpoint in ("link","redraw"):
                        state = design_action(display, endpoint, data)
                    elif endpoint == "preview":
                        state = obj.preview(data["revision"], data["parameter"], data["value"])
                    elif endpoint == "edit":
                        state = obj.edit(data["revision"], data.get("goals"), data.get("parameters"), actor="用户")
                    else:
                        state = obj.set_running(endpoint == "run")
                    return self.reply(200, state)
                except (tuning.TuneError, ValueError, TypeError, KeyError, OSError, ArithmeticError) as exc:
                    return self.reply(409 if "版本冲突" in str(exc) else 400, {"error": str(exc)})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}{self.prefix}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()


def control(action="open", view="auto"):
    global _WINDOW
    if view not in ("auto", *_VIEWS):
        raise ValueError("view 取 auto / home / tuning / virtuoso / report")
    with _LOCK:
        if action == "close":
            old, _WINDOW = _WINDOW, None
        elif action == "status":
            return {"status": "ready", "url": _WINDOW.url, "views": _WINDOW.state()} if _WINDOW else {"status": "closed"}
        elif action == "open":
            if not _WINDOW:
                _WINDOW = Display().start()
                _WINDOW.report = _REPORT
            suffix = "" if view == "auto" else "#" + view
            return {"status": "ready", "url": _WINDOW.url + suffix, "views": _WINDOW.state()}
        else:
            raise ValueError("action 取 open / status / close")
    if old:
        old.close()
    return {"status": "closed"}


def publish_design(result,page=None,session=None):
    """Bind only a generated analog deck, never a caller-selected file."""
    global _DESIGN
    from .synthesis import ANALOG
    files=result["files"]
    if page is None:page=Path(files["index.html"]).read_bytes()
    binding=None
    if result["family"] in ANALOG:
        binding=dict(session=session,requirements=result["requirements"],family=result["family"],
                     text=Path(files["design.sp"]).read_text(encoding="utf-8"))
    with _LOCK:
        publish_report(page)
        if binding:_DESIGN=dict(id=_REPORT[0],**binding)


def design_action(display,action,data):
    from .design import design
    with _LOCK:
        active=_DESIGN
        if _WINDOW is not display or not active or active["id"]!=data.get("id"):
            raise ValueError("设计已更新，请刷新")
        req=active["requirements"]
        if action=="link":
            if set(data)!={"id"}:raise ValueError("参数无效")
            ctx=tuning.start(text=active["text"],goals=req["goals"],run=False,only_new=True)
            active["session"]=ctx["id"]
            return {"id":ctx["id"]}
        w=tuning.current()
        if (set(data)!={"id","revision","session"} or active["session"]!=w.id or
            w.id!=data["session"] or type(data["revision"]) is not int):
            raise ValueError("调参会话已更换")
        snap=w.snapshot(False)
        if data["revision"]!=snap["revision"] or snap["running"]:
            raise ValueError("请在本轮结束或暂停后刷新重绘")
        cfg=snap["config"]
        final=snap["status"]=="finished" and snap["latest"]
        values=final["values"] if final else {k:v["value"] for k,v in cfg["parameters"].items()}
    if not display.design_lock.acquire(blocking=False):
        raise ValueError("正在生成另一份设计")
    try:
        result=design(req["request"],family=active["family"],supply_v=req["supply_v"],
                      load_ohm=req["load_ohm"],load_f=req["load_f"],search="off",
                      goals=cfg["goals"],values=values,model_card=req.get("model_card","smic018_typ"),
                      miller_sizing=req.get("miller_sizing","standard"))
        with _LOCK,w.cv:
            if _WINDOW is not display or _DESIGN is not active or _tuning() is not w or w.closed or w.running or w.revision!=snap["revision"]:
                raise ValueError("版本冲突，未切换报告")
            publish_design(result,session=w.id)
            return {"id":_REPORT[0],"files":result["files"]}
    finally:
        display.design_lock.release()


def publish_report(page):
    """Safety: callers pass bytes of freshly generated report, not a URL/path."""
    global _REPORT, _DESIGN
    with _LOCK:
        _DESIGN = None
        _REPORT = (secrets.token_hex(12), page)
        if _WINDOW:
            _WINDOW.report = _REPORT


def handoff(view, *, force=False):
    """Return explicit browser-use instruction only when opening is requested.

    The host controls its side panel: this never calls an external browser,
    toggles a client setting, or claims it has opened a host window.
    """
    if not force and not auto_expand():
        return ""
    url = control("open", view)["url"]
    return ("\nCMOS_DISPLAY_OPEN: " + url +
            "\n下一步先调用 ZCode 官方 Browser Use：若已打开 CMOS Studio 工作台，"
            "选中并导航该标签页，否则新建标签页打开此完整 URL（新建时右侧面板自动展开）。"
            "确认工作台可见后再继续，不要只在聊天输出链接；不支持自动浏览时才给用户 URL。"
            "不要反复抢占用户主动关闭的窗口，不要使用外部浏览器。\n")
