"""Revisioned live optimizer workbench, shared by browser and MCP.

A running revision is immutable. An edit cancels at the next solver checkpoint
and restarts from the newly configured values; stale iterations never become
the result of a new revision. GUI polling does not run a solver.
"""
from __future__ import annotations

import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import re
import secrets
import threading
import time

from . import api as A, metrics as MT, optimize as OP
from .units import parse_value

PAGE = Path(__file__).with_name("tuning.html")
_LIMIT = 2000
_NAME = re.compile(r"^[a-zA-Z0-9_][a-zA-Z0-9_.:-]{0,127}$")
class TuneError(ValueError):
    pass


def number(value):
    if isinstance(value, bool):
        raise TuneError("数值不能是布尔值")
    try:
        v = float(parse_value(value)) if isinstance(value, str) else float(value)
    except (TypeError, ValueError, OverflowError):
        raise TuneError(f"无效数值：{value!r}") from None
    if not math.isfinite(v):
        raise TuneError("数值必须是有限数")
    return v


def goal(g):
    if not isinstance(g, dict):
        raise TuneError("目标使用 {op, value, weight} 或 {op:'range', lo, hi, weight}")
    op = g.get("op")
    weight = number(g.get("weight", 1))
    if weight <= 0:
        raise TuneError("权重必须为正")
    if op == "range":
        lo, hi = number(g.get("lo")), number(g.get("hi"))
        if lo > hi:
            raise TuneError("目标区间下限不能大于上限")
        return {"op": op, "lo": lo, "hi": hi, "value": lo/2 + hi/2, "weight": weight}
    if op not in ("min", "max", "target"):
        raise TuneError("op 必须为 min/max/target/range")
    return {"op": op, "value": number(g.get("value")), "weight": weight}


def initial_config(nl, proc, goals=None, values=None, locked=None, bounds=None):
    vs = dict(nl.params)
    vs.update(A._vals(nl, values) or {})
    if set(vs) - set(nl.params):
        raise TuneError("存在未知参数")
    vars_ = nl.variables
    locks = {nl.canon(n) for n in (locked or [])}
    if locks - set(vs):
        raise TuneError("存在未知锁定参数")
    bb = {nl.canon(k): v for k, v in (bounds or {}).items()}
    if set(bb) - set(vars_):
        raise TuneError("范围只能设置网表中的 tune 变量")
    gs = OP._parse_goals(nl.goals or {})
    gs.update(OP._parse_goals(goals or {}))
    gs = {n: goal(g) for n, g in gs.items()}
    if not gs:
        raise TuneError("请先定义至少一个目标")
    ps = {}
    for n, v in vs.items():
        v = number(v)
        var = vars_.get(n)
        row = {"value": v, "unit": getattr(var, "unit", "") or "", "tunable": var is not None,
               "log": bool(var.log and v > 0) if var else False,
               "locked": var is None or bool(var.locked) or n in locks}
        if var:
            lo, hi = bb[n] if n in bb else (var.lo, var.hi)
            if row["log"]:
                lo = v / 5 if lo is None else lo
                hi = v * 5 if hi is None else hi
            else:
                d = .25 * max(abs(v), 1e-3)
                lo = v-d if lo is None else lo
                hi = v+d if hi is None else hi
            row.update(lo=number(lo), hi=number(hi))
        ps[n] = row
    cfg = {"goals": gs, "parameters": ps}
    validate(cfg)
    return cfg


def validate(cfg):
    if not cfg["goals"] or len(cfg["goals"]) > 64:
        raise TuneError("至少一个且至多 64 个目标")
    for n, g in cfg["goals"].items():
        if not _NAME.fullmatch(n):
            raise TuneError("无效指标名称")
        goal(g)
    for n, p in cfg["parameters"].items():
        v = number(p["value"])
        if not p["tunable"]:
            if not p["locked"]:
                raise TuneError(f"{n}: 非 tune 参数不能解锁")
            continue
        lo, hi = number(p["lo"]), number(p["hi"])
        if not (lo < hi and lo <= v <= hi):
            raise TuneError(f"{n}: 必须满足 下限 < 上限，且当前值位于范围内")
        if p["log"] and lo <= 0:
            raise TuneError(f"{n}: 对数范围下限必须为正")


def metric_unit(name):
    sp = MT.split_metric(name)
    if not sp:
        return ""
    _, scale, unit = sp
    prefix = next((p for factor, p in MT._PREFIXES.values() if factor == scale), "")
    return prefix + MT._UNITS[unit]


def sanitize(obj):
    """JSON-safe numeric snapshots (no NaN or Infinity in browser responses)."""
    if isinstance(obj, dict):
        return {str(k):sanitize(v) for k,v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize(v) for v in obj]
    if hasattr(obj, "item"):
        return sanitize(obj.item())
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    return obj


def nl_depends(nl,name):
    return [pe.name for pe in nl.elems if name in nl.depends(pe.name)]


class Workbench:
    def __init__(self, nl, proc, src, cfg, options=None):
        self.nl, self.proc, self.src = nl, proc, src
        self.bindings={n:nl_depends(nl,n) for n in nl.variables}
        self.id = secrets.token_hex(6)
        self.token = secrets.token_urlsafe(24)
        self.cv = threading.Condition(threading.RLock())
        self.config, self.revision = copy.deepcopy(cfg), 1
        self.events, self.seq, self.edits = [], 0, []
        self.latest, self.best = None, None
        self.phase, self.status, self.error, self.result = "ready", "paused", "", None
        self.running, self.closed = False, False
        self.options = {"n_scan": 60, "n_seeds": 2, "max_iter": 20, "time_budget": 120.0, **(options or {})}
        self.options.setdefault("search", "lhs")
        if self.options["search"] not in ("lhs", "de"):
            raise TuneError("search 取 lhs 或 de")
        if self.options["search"] == "de" and int(self.options["n_scan"]) < 10:
            raise TuneError("差分进化至少需要 10 次扫描")
        for k in ("n_scan","n_seeds","max_iter"):
            self.options[k] = int(self.options[k])
            if not 1 <= self.options[k] <= 10000:
                raise TuneError(f"{k} 超出范围")
        self.options["time_budget"] = number(self.options["time_budget"])
        if not 1 <= self.options["time_budget"] <= 3600:
            raise TuneError("time_budget 需为 1–3600 秒")
        self.server = self.worker = None

    def snapshot(self, history=True):
        with self.cv:
            return sanitize({"id": self.id, "title": self.nl.title, "source": self.src,
                "process": self.proc.name, "revision": self.revision, "status": self.status,
                "phase": self.phase, "error": self.error, "config": copy.deepcopy(self.config),
                "metric_units": {n:metric_unit(n) for n in self.config["goals"]},
                "latest": copy.deepcopy(self.latest), "best": copy.deepcopy(self.best),
                "event_count": self.seq, "events": copy.deepcopy(self.events) if history else [],
                "edits": copy.deepcopy(self.edits[-50:]), "result": self.result, "options": self.options,
                "running": self.running,"bindings": self.bindings})

    def edit(self, revision, goals=None, parameters=None, actor="AI"):
        with self.cv:
            if self.closed:
                raise TuneError("会话已关闭")
            if type(revision) is not int or revision != self.revision:
                raise TuneError(f"版本冲突：当前为 r{self.revision}；重新读取后再编辑")
            cfg = copy.deepcopy(self.config)
            for n, g in (goals or {}).items():
                n = str(n).lower()
                if g is None:
                    cfg["goals"].pop(n, None)
                else:
                    cfg["goals"][n] = goal(g)
            for n, patch in (parameters or {}).items():
                n = self.nl.canon(n)
                if n not in cfg["parameters"]:
                    raise TuneError(f"未知参数：{n}")
                if not isinstance(patch, dict) or set(patch) - {"value","lo","hi","locked"}:
                    raise TuneError("参数仅允许编辑 value/lo/hi/locked")
                p = cfg["parameters"][n]
                for k, v in patch.items():
                    if k == "locked":
                        if type(v) is not bool:
                            raise TuneError("locked 必须为布尔值")
                        p[k] = v
                    elif k in ("lo","hi") and not p["tunable"]:
                        raise TuneError(f"{n}: 固定非 tune 参数没有可调范围")
                    else:
                        p[k] = number(v)
            validate(cfg)
            if cfg == self.config:
                return self.snapshot(False)
            old = self.revision
            self.config, self.revision = cfg, old + 1
            self.latest = self.best = None
            self.result = None
            self.edits.append({"revision":self.revision,"actor":actor,"time":time.time(),
                               "goals":list((goals or {}).keys()), "parameters":list((parameters or {}).keys())})
            self.phase = "restart" if self.running else "ready"
            self.status = "restarting" if self.running else "paused"
            self.error = ""
            self.cv.notify_all()
            return self.snapshot(False)

    def event(self, rev, stage, point):
        with self.cv:
            if self.closed or not self.running or rev != self.revision:
                return
            p = sanitize(point)
            self.seq += 1
            p.update(seq=self.seq, revision=rev, stage=stage, time=time.time())
            p.pop("u",None)
            self.events.append(p)
            if len(self.events) > _LIMIT:
                del self.events[:len(self.events)-_LIMIT]
            self.phase = stage
            if "metrics" in p:
                gs = self.config["goals"]
                p["goal_status"] = {k: MT.goal_residual(k, p["metrics"].get(k), g["op"], MT.goal_target(g))[0]
                                    for k,g in gs.items()}
                if stage != "rejected":
                    self.latest = p
                if p.get("ok") and p.get("F") is not None and p.get("feasible") is True:
                    if self.best is None or p["F"] < self.best["F"]:
                        self.best = p
            self.cv.notify_all()

    def preview(self, revision, parameter, value):
        """One isolated point, no changes to the optimizer or saved history."""
        with self.cv:
            if self.closed or type(revision) is not int or revision!=self.revision:
                raise TuneError("版本冲突，请重读当前配置")
            cfg = copy.deepcopy(self.config)
            name = self.nl.canon(parameter)
            p = cfg["parameters"][name]
            v = number(value)
            if p["locked"] or not p["tunable"] or not p["lo"]<=v<=p["hi"]:
                raise TuneError("参数已固定或超出范围")
            values = {k:row["value"] for k,row in cfg["parameters"].items()}
            values[name] = v
            nl = copy.deepcopy(self.nl)
        r = MT.analyze(nl,values,self.proc,fast=True,curves=False)
        with self.cv:
            if self.closed or self.revision!=revision:
                raise TuneError("版本冲突，试调点已过期")
        return sanitize({"revision":revision,"value":v,"parameter":name,"ok":r.ok,
                         "metrics":{k:MT.metric_in(r.metrics,k) if r.ok else None for k in cfg["goals"]},
                         "devices":nl_depends(nl,name),"message":r.message})

    def _cancel(self, rev):
        with self.cv:
            return self.closed or not self.running or self.revision != rev

    def _run(self, rev, cfg):
        nl = copy.deepcopy(self.nl)
        # The dashboard config is the sole authority for goal and lock edits.
        nl.goals = copy.deepcopy(cfg["goals"])
        values = {n:p["value"] for n,p in cfg["parameters"].items()}
        bounds = {n:(p["lo"],p["hi"]) for n,p in cfg["parameters"].items() if p["tunable"]}
        names = [n for n,p in cfg["parameters"].items() if p["tunable"] and not p["locked"]]
        for n, var in nl.variables.items():
            var.locked = n not in names
        if not names:
            r = MT.analyze(nl, values, self.proc)
            self.event(rev,"final",{"values":values,"ok":r.ok,
                       "metrics":{k:MT.metric_in(r.metrics,k) for k in cfg["goals"]},"note":"全部变量固定，仅分析"})
            return r
        nl.goals = {}
        result = OP.optimize(nl, process=self.proc, goals=cfg["goals"], variables=names,
                             bounds=bounds, base=values, **self.options,
                             on_event=lambda stage,p:self.event(rev,stage,p), should_cancel=lambda:self._cancel(rev))
        self.event(rev,"final",{"values":result.all_values, "metrics":{k:MT.metric_in(result.result.metrics,k)
                   for k in list(cfg["goals"])+["margin_min_mv"]}, "F":result.cost,"ok":result.result.ok,
                   "feasible":not OP.infeasible_reason(result.result,result.problem.ref),
                   "note":"完整分析最终候选点："+("指标达标" if result.achieved else "存在未达标指标")})
        return result

    def _work(self):
        while True:
            with self.cv:
                while not self.running and not self.closed:
                    self.cv.wait()
                if self.closed:
                    return
                rev, cfg = self.revision, copy.deepcopy(self.config)
                self.status, self.phase = "running", "baseline"
            try:
                result = self._run(rev, cfg)
                with self.cv:
                    if self._cancel(rev):
                        continue
                    if isinstance(result, MT.Analysis):
                        data = result.to_dict(curves=True)
                        data["circuit"] = A._circuit(self.nl, result.values, self.proc)
                        data["meta"] = A._meta("analysis", self.nl, self.src, self.proc)
                        self.result = A._save(f"analysis_live_{self.id}_r{rev}.json", data)
                    elif result is not None:
                        data = result.to_dict(include_scan=True)
                        data["circuit"] = A._circuit(self.nl, result.all_values, self.proc)
                        data["meta"] = A._meta("optimize", self.nl, self.src, self.proc)
                        self.result = A._save(f"optimize_live_{self.id}_r{rev}.json", data)
                    self.running, self.status, self.phase = False, "finished", "final"
            except OP.OptimizationCancelled:
                continue
            except Exception as ex:
                with self.cv:
                    if not self._cancel(rev):
                        self.error = str(ex)[:400]
                        self.running, self.status, self.phase = False, "error", "error"

    def set_running(self, run):
        with self.cv:
            if self.closed:
                raise TuneError("会话已关闭")
            if run and not self.running:
                # Every new run gets its own revision to invalidate an old worker.
                self.revision += 1
                self.latest = self.best = None
                self.result = None
                self.error = ""
                self.running, self.status, self.phase = True, "running", "baseline"
            elif not run and self.running:
                self.running = False
                self.status, self.phase = "paused", "paused"
            self.cv.notify_all()
            return self.snapshot(False)

    def start(self, run=True):
        ws = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass

            def route(self):
                if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                    return None
                root=f"/s/{ws.token}/"
                path=self.path.split("?",1)[0]
                return path[len(root):] if path.startswith(root) else None

            def reply(self, status, content, mime="application/json"):
                body = content if isinstance(content,bytes) else json.dumps(sanitize(content),ensure_ascii=False,allow_nan=False).encode()
                self.send_response(status)
                self.send_header("Content-Type",mime)
                self.send_header("Content-Length",str(len(body)))
                self.send_header("Cache-Control","no-store")
                self.send_header("Referrer-Policy","no-referrer")
                self.send_header("X-Content-Type-Options","nosniff")
                self.send_header("Content-Security-Policy","default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError,ConnectionResetError):
                    pass

            def do_GET(self):
                route=self.route()
                if route == "":
                    self.reply(200,PAGE.read_bytes(),"text/html; charset=utf-8")
                elif route == "state":
                    self.reply(200,ws.snapshot())
                else:
                    self.reply(404,{"error":"not found"})

            def do_POST(self):
                route=self.route()
                if route not in ("edit","run","pause","preview"):
                    return self.reply(404,{"error":"not found"})
                if self.headers.get("Origin") != f"http://127.0.0.1:{self.server.server_port}" or self.headers.get("Content-Type","").split(";")[0] != "application/json":
                    return self.reply(403,{"error":"本地同源 JSON 请求才可编辑"})
                try:
                    size=int(self.headers.get("Content-Length",0))
                    if not 0 < size <= 65536:
                        raise TuneError("请求大小无效")
                    obj=json.loads(self.rfile.read(size))
                    if not isinstance(obj,dict):
                        raise TuneError("请求必须为对象")
                    if route == "preview":
                        s=ws.preview(obj["revision"],obj["parameter"],obj["value"])
                    elif route == "edit":
                        s=ws.edit(obj["revision"],obj.get("goals"),obj.get("parameters"),actor="用户")
                    else:
                        s=ws.set_running(route=="run")
                    self.reply(200,s)
                except (TuneError,ValueError,KeyError,TypeError) as ex:
                    self.reply(409 if "版本冲突" in str(ex) else 400,{"error":str(ex)})
        self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.server.daemon_threads=True
        self.url=f"http://127.0.0.1:{self.server.server_port}/s/{self.token}/"
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.worker=threading.Thread(target=self._work,daemon=True)
        self.worker.start()
        if run:
            self.set_running(True)
        return self.url

    def close(self):
        with self.cv:
            self.closed=True
            self.running=False
            self.cv.notify_all()
        if self.server:
            self.server.shutdown()
            self.server.server_close()


_LOCK = threading.RLock()
_CURRENT = None


def start(path=None,text=None,goals=None,values=None,locked=None,bounds=None,process=None,run=True,only_new=False,**options):
    global _CURRENT
    with _LOCK:
        if _CURRENT and only_new:
            raise TuneError("请先停止已有调参会话")
        if _CURRENT and _CURRENT.running:
            raise TuneError("已有调参会话运行中；请先暂停或停止")
        nl,proc,src=A._load(path,text,process)
        cfg=initial_config(nl,proc,goals,values,locked,bounds)
        ws=Workbench(nl,proc,src,cfg,options)
        if _CURRENT:
            _CURRENT.close()
        ws.start(run)
        _CURRENT=ws
        return {"url":ws.url, **ws.snapshot(False)}


def current():
    if not _CURRENT:
        raise TuneError("先启动 cmos_tune_start")
    return _CURRENT


def control(action):
    global _CURRENT
    with _LOCK:
        w=current()
        if action=="status":
            return {"url":w.url,**w.snapshot(False)}
        if action in ("run","pause"):
            return {"url":w.url,**w.set_running(action=="run")}
        if action=="stop":
            w.close()
            _CURRENT=None
            return {"status":"stopped"}
        raise TuneError("action 取 status / run / pause / stop")
