"""Local, session-scoped display shell. Never starts a VM or a solver.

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
        self.report = None  # (opaque revision key, generated page bytes)
        self.server = None

    def state(self):
        w, g = _tuning(), _gui()
        with _LOCK:
            report = self.report
        # IDs pin a frame to a *particular* session, never a replacement with
        # the same optimizer revision. No underlying server URLs are exposed.
        return {
            "tuning": {"id": w.id, "label": "调参工作台"} if w else None,
            "virtuoso": {"id": g.token, "label": "Virtuoso 实时画面"} if g else None,
            "report": {"id": report[0], "label": "分析报告"} if report else None,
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
                kind, obj, endpoint = self.resolve(self.route())
                if kind != "tuning" or endpoint not in ("edit", "run", "pause"):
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
                    if endpoint == "edit":
                        state = obj.edit(data["revision"], data.get("goals"), data.get("parameters"), actor="用户")
                    else:
                        state = obj.set_running(endpoint == "run")
                    return self.reply(200, state)
                except (tuning.TuneError, ValueError, TypeError, KeyError) as exc:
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


def publish_report(page):
    """Safety: callers pass bytes of freshly generated report, not a URL/path."""
    global _REPORT
    with _LOCK:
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
