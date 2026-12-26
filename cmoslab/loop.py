"""步进设计循环：由助手逐步驱动的“设数值 → 测试 → 看指标 → 改数值”。

与 :mod:`cmoslab.optimize` 的全自动优化互补：这里每次只走一步——分析当前点、判定目标、
按灵敏度给出一组建议数值，全部历史落盘到 ``out/cmoslab/loop/iterations.json``，
浮窗（loop.html，经 localhost 服务实时轮询）和对话内嵌片段都从这份历史取数据。
采纳建议、否决、手改数值都由助手在聊天里决定，插件不做主。
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import api as A
from . import bias as B
from . import metrics as MT
from . import optimize as OP
from .units import eng

LOOP_DIR = None          # 延迟初始化：api.out_dir() 依赖环境变量
_SERVER = None
_SERVER_LOCK = threading.Lock()


def _dir() -> str:
    global LOOP_DIR
    if LOOP_DIR is None:
        LOOP_DIR = os.path.join(A.out_dir(), "loop")
        os.makedirs(LOOP_DIR, exist_ok=True)
    return LOOP_DIR


def _hist_path() -> str:
    return os.path.join(_dir(), "iterations.json")


def _read_hist() -> dict:
    p = _hist_path()
    if os.path.isfile(p):
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except Exception:                                        # noqa: BLE001
            pass
    return {"steps": []}


def _write_hist(h: dict):
    tmp = _hist_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(h, f, ensure_ascii=False, default=A._jd)
    os.replace(tmp, _hist_path())


def _mk_problem(nl, goals, locked, bounds, values):
    for n in (locked or []):
        v = nl.variables.get(nl.canon(n))
        if v is not None:
            v.locked = True
    return OP.build_problem(nl, None, goals=goals, variables=None, bounds=bounds,
                            constraints={"slack": 0.0, "reg": 0.0}, base=A._vals(nl, values) or None)


# ---------------------------------------------------------------- 会话
def loop_reset(path=None, text=None, goals=None, values=None, locked=None, bounds=None, process=None, note="") -> dict:
    """开一个新的循环会话：目标、范围、起点写进 iterations.json 的头部。"""
    try:
        nl, proc, src = A._load(path, text, process)
        pr = _mk_problem(nl, goals, locked, {k: A._num(v) if isinstance(v, str) else v for k, v in (bounds or {}).items()}, values)
        h = _read_hist()
        locked_names = [nl.canon(n) for n in (locked or []) if nl.variables.get(nl.canon(n)) is not None]
        h = {"title": nl.title, "path": src, "process": proc.name, "started": time.strftime("%Y-%m-%d %H:%M:%S"),
             "goals": {k: dict(g) for k, g in pr.goals.items()}, "locked": locked_names,
             "names": pr.names, "bounds": [{"name": n, "lo": pr.lo[j], "hi": pr.hi[j], "log": bool(pr.log[j])} for j, n in enumerate(pr.names)],
             "base": dict(pr.base), "note": note, "steps": []}
        _write_hist(h)
        L = [f"循环会话已开始：{nl.title}（{src}，工艺 {proc.name}）",
             "  目标：" + "；".join(f"{k} {MT.goal_text(k,g)}" for k, g in pr.goals.items()),
             "  可动变量：" + "，".join(pr.names) + (f"；锁定：{'，'.join(h['locked'])}" if h["locked"] else "")]
        return A._ok("\n".join(L), {"loop": _hist_path()})
    except Exception as ex:                                          # noqa: BLE001
        return A.fail(f"{type(ex).__name__}: {ex}")


# ---------------------------------------------------------------- 一步
def iterate(path=None, text=None, goals=None, values=None, locked=None, bounds=None, apply=False, step=0.15,
            process=None, note="", fast=False) -> dict:
    """一步：分析当前数值 → 判定目标 → 给出（或采纳）下一组数值。``values`` 缺省用上一轮的当前值。"""
    t0 = time.time()
    try:
        nl, proc, src = A._load(path, text, process)
        h = _read_hist()
        if locked is None:
            locked = h.get("locked") or []
        cur = dict(h.get("base") or {})
        if h.get("steps"):
            s_ = h["steps"][-1]
            cur.update((s_.get("proposal") if s_.get("accepted") else s_.get("values")) or {})
        cur.update(A._vals(nl, values) or {})
        goals = goals if goals is not None else h.get("goals")
        if bounds is None:
            bounds = {b["name"]:(b["lo"],b["hi"]) for b in h.get("bounds",[])}
        pr = _mk_problem(nl, goals, locked, {k: A._num(v) if isinstance(v, str) else v for k, v in (bounds or {}).items()}, cur)
        if locked != h.get("locked"):
            h["locked"] = [nl.canon(n) for n in (locked or []) if nl.variables.get(nl.canon(n)) is not None]
        u0 = pr.u(cur)
        r = MT.analyze(nl, pr.values(u0, full=True), proc, fast=fast)
        if not r.ok:
            msg = f"当前点直流不收敛：{r.message or ''}"
            h["steps"].append({"t": time.strftime("%H:%M:%S"), "values": {n: cur.get(n) for n in pr.names},
                               "ok": False, "message": msg, "note": note})
            _write_hist(h)
            return A.fail(msg, "退回上一步的数值（把我上一轮给的 values 原样发回即可），或缩小改动幅度。")
        res, info = OP.residual(pr, r)
        goals_now = {k: {"value": v[0], "ok": v[1]} for k, v in info.items() if k in pr.goals}
        unmet = [k for k, g in pr.goals.items() if not goals_now.get(k, {"ok": False})["ok"]]

        # ---- 建议：未达标目标的加权方向（灵敏度大者优先），归一化坐标里走 step
        prop_u, why = u0.copy(), []
        if unmet:
            sens = B.metric_sensitivities(nl, names=pr.names, values=pr.values(u0, full=True), process=proc,
                                          metrics=tuple(unmet), rel=0.03)
            S = sens.get("S") or []
            grad = [0.0] * len(pr.names)
            for j, mk in enumerate(unmet):
                g = pr.goals[mk]
                v = goals_now.get(mk,{}).get("value")
                if v is None:
                    continue
                target = min(max(v,g["lo"]),g["hi"]) if g["op"]=="range" else g["value"]
                sgn = 1.0 if target > v else -1.0
                sc = 10.0 if mk.endswith(("_db", "_deg", "_pct")) else max(abs(target), 1e-12)
                gap = g["weight"] * abs(target-v) / sc
                for i in range(len(pr.names)):
                    if sens.get("ok", [True] * len(pr.names))[i] and S and S[i][j] is not None and math.isfinite(S[i][j]):
                        grad[i] += sgn * gap * S[i][j]
            nrm = max(abs(x) for x in grad) or 1.0
            stp = float(step)
            for i in range(len(pr.names)):
                if abs(grad[i]) / nrm < 0.08:
                    continue
                u_try = min(max(u0[i] + stp * grad[i] / nrm, 0.0), 1.0)
                if abs(u_try - u0[i]) > 1e-3:
                    prop_u[i] = u_try
                    d = "↑" if u_try > u0[i] else "↓"
                    why.append(f"{pr.names[i]} {d} {eng(pr.v1(i, u0[i]))} → {eng(pr.v1(i, u_try))}")
            # 步长出界/有管子掉饱和：折半重试（最多 3 次）
            for _ in range(3):
                r_try = MT.analyze(nl, pr.values(prop_u, full=True), proc, fast=True)
                bad = OP._bad_step(r, r_try, pr.cons, pr.ref)
                if not bad:
                    break
                prop_u = [0.5 * (a + b) for a, b in zip(prop_u, u0)]
                why.append(f"试探步{bad}，步长折半")
        prop_vals = pr.values(prop_u)
        prop_full = pr.values(prop_u, full=True)
        accepted = bool(apply)
        entry = {"t": time.strftime("%H:%M:%S"), "values": {n: cur.get(n) for n in pr.names},
                 "metrics": {k: MT.metric_in(r.metrics, k) for k in list(pr.goals) + ["margin_min_mv", "power_uw"]},
                 "goals": goals_now, "ok": True, "unmet": unmet,
                 "proposal": {n: prop_vals[n] for n in pr.names}, "proposal_u": [float(x) for x in prop_u],
                 "accepted": accepted, "why": why, "note": note, "elapsed": time.time() - t0}
        h.setdefault("steps", []).append(entry)
        h["names"], h["goals"] = pr.names, {k: dict(g) for k, g in pr.goals.items()}
        h["bounds"] = [{"name":n,"lo":float(pr.lo[j]),"hi":float(pr.hi[j]),"log":bool(pr.log[j])} for j,n in enumerate(pr.names)]
        _write_hist(h)
        _ensure_server()

        L = [f"第 {len(h['steps'])} 步（{'已采纳' if accepted else '仅建议'}，用时 {entry['elapsed']:.1f} s）：",
             "  当前：" + "；".join(f"{k} {MT._fmt(k, goals_now[k]['value'])} {'✓' if goals_now[k]['ok'] else '✗（目标 ' + MT._fmt(k, pr.goals[k]['value']) + '）'}"
                                for k in pr.goals)]
        if unmet:
            L.append("  建议下一组：" + ("；".join(why) if why else "（灵敏度方向都在范围内顶死，先放宽范围或换目标权重）"))
        else:
            L.append("  全部目标达成，循环可以结束。")
        if not accepted and unmet:
            L.append("  要采纳就把 values 设为：" + json.dumps({n: _short(prop_vals[n]) for n in pr.names}, ensure_ascii=False) + "（或 cmos_iterate apply=true）")
        return A._ok("\n".join(L), {"step": len(h["steps"]), "goals": goals_now, "proposal": prop_vals,
                                    "proposal_all": prop_full, "accepted": accepted, "loop": _hist_path()})
    except Exception as ex:                                          # noqa: BLE001
        return A.fail(f"{type(ex).__name__}: {ex}")


def _short(v):
    if v is None:
        return None
    a = abs(v)
    for sc in (1e9, 1e6, 1e3, 1.0, 1e-3, 1e-6, 1e-9, 1e-12):
        if a >= sc * 0.9995:
            return round(v / sc, 4) * sc
    return v


# ---------------------------------------------------------------- 浮窗服务
class _H(BaseHTTPRequestHandler):
    def do_GET(self):                                                # noqa: N802
        d = _dir()
        name = self.path.split("?")[0].lstrip("/") or "loop.html"
        if name == "iterations.json":
            body = open(_hist_path(), "rb").read() if os.path.isfile(_hist_path()) else b"{}"
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        p = os.path.normpath(os.path.join(d, name))
        if not p.startswith(os.path.normpath(d)) or not os.path.isfile(p):
            self.send_error(404)
            return
        ctype = "text/html; charset=utf-8" if p.endswith(".html") else ("image/png" if p.endswith(".png") else "application/json")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with open(p, "rb") as f:
            self.wfile.write(f.read())

    def log_message(self, *a):                                       # noqa: N802
        pass


def _ensure_server() -> dict | None:
    with _SERVER_LOCK:
        global _SERVER
        if _SERVER is not None:
            return {"port": _SERVER[1]}
        try:
            s = ThreadingHTTPServer(("127.0.0.1", 0), _H)
            port = s.server_address[1]
            t = threading.Thread(target=s.serve_forever, daemon=True)
            t.start()
            _SERVER = (s, port, t)
            with open(os.path.join(_dir(), "server.json"), "w", encoding="utf-8") as f:
                json.dump({"port": port, "started": time.strftime("%Y-%m-%d %H:%M:%S")}, f)
            _write_loop_html()
            return {"port": port}
        except Exception as ex:                                      # noqa: BLE001
            return {"error": str(ex)}


def loop_server(action: str = "start") -> dict:
    """起/停浮窗的 localhost 服务。"""
    global _SERVER
    if action == "stop":
        with _SERVER_LOCK:
            if _SERVER is not None:
                _SERVER[0].shutdown()
                _SERVER = None
                try:
                    os.remove(os.path.join(_dir(), "server.json"))
                except OSError:                                  # noqa: BLE001
                    pass
                return A._ok("浮窗服务已停止。")
        return A._ok("浮窗服务本来就没在跑。")
    r = _ensure_server() or {}
    if "port" not in r:
        return A.fail(f"起不了服务：{r.get('error')}")
    _write_loop_html()
    url = f"http://127.0.0.1:{r['port']}/loop.html"
    return A._ok(f"浮窗服务已启动：{url}\n在浏览器打开这个地址，迭代过程实时刷新（每 1 s 轮询）。",
                 {"url": url, "port": r["port"]}, {"url": url})


def _write_loop_html():
    """浮窗页面：轮询 iterations.json，画目标轨迹、当前值表与每步建议。"""
    html = _LOOP_HTML
    with open(os.path.join(_dir(), "loop.html"), "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    with open(os.path.join(_dir(), "cmos-iter.html"), "w", encoding="utf-8", newline="\n") as f:
        f.write(_ITER_FRAG)


_LOOP_HTML = r"""<!doctype html>
<html lang="zh-CN" data-zcode-design>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>设计循环 · CMOS Studio</title>
<style>
:root{--fg:#171717;--muted:#5c5c5c;--border:rgba(0,0,0,.14);--grid:rgba(0,0,0,.06);--s1:#0070f3;--s2:#171717;--s4:#de1d8d;
--warn:#a8200d;--ok:#0a7f3f;--surface:#fff;--font:'Segoe UI Variable Text','Segoe UI','PingFang SC','Microsoft YaHei UI',sans-serif;
--mono:'Cascadia Mono','Consolas',ui-monospace,monospace}
*{box-sizing:border-box}
body{margin:0;padding:20px;font:15px/1.5 var(--font);color:var(--fg);background:#fafafa}
h1{font-size:1.5rem;font-weight:600;letter-spacing:-.02em;margin:0}
.meta{color:var(--muted);font-size:.85rem;margin:4px 0 0}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:8px;margin-top:14px}
.kpi{background:var(--surface);box-shadow:0 0 0 1px var(--border);border-radius:8px;padding:12px}
.kpi .l{font-size:.72rem;color:var(--muted);letter-spacing:.02em;margin:0}
.kpi .v{font-size:1.4rem;font-weight:600;font-variant-numeric:tabular-nums;margin:2px 0}
.kpi .s{font-size:.75rem;margin:0;color:var(--muted)}
.kpi.bad .s{color:var(--warn)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:16px;margin-top:16px}
figure{margin:0;background:var(--surface);box-shadow:0 0 0 1px var(--border);border-radius:8px;padding:12px}
figcaption{font-size:.75rem;color:var(--muted);margin-top:4px}
svg{display:block;width:100%;height:auto}
svg text{fill:var(--fg);font-size:12px;font-family:var(--font)}
.lab{fill:var(--muted)}
.gridl{stroke:var(--grid);stroke-width:1}
.frame{fill:none;stroke:var(--border)}
.ref{stroke:var(--muted);stroke-width:1;stroke-dasharray:4 3}
path.ln{fill:none;stroke:var(--s1);stroke-width:1.8}
table{width:100%;border-collapse:collapse;font-size:.85rem;font-variant-numeric:tabular-nums}
th,td{padding:5px 8px;border-bottom:1px solid var(--grid);text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}
th{color:var(--muted);font-weight:500}
.ok{color:var(--ok)}.bad{color:var(--warn)}
.head{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap}
.live{font-size:.75rem;color:var(--muted)}
.live b{color:var(--ok);font-weight:500}
.note{font-family:var(--mono);font-size:.75rem;color:var(--muted);white-space:pre-wrap}
</style>
</head>
<body>
<div class="head"><h1>设计循环</h1><span class="live" id="live">等待数据…</span></div>
<p class="meta" id="meta"></p>
<div class="kpis" id="kpis"></div>
<div class="grid">
  <figure><div id="chart"></div><figcaption>各目标指标随迭代步的变化（虚线 = 目标值；× 后缀的步是被否决的建议）</figcaption></figure>
  <figure><table id="vals"><caption>当前数值（范围）</caption></table>
          <table id="why" style="margin-top:10px"><caption>最近一步</caption></table></figure>
</div>
<script>
const SCALES = [["g",1e9],["meg",1e6],["k",1e3],["",1],["m",1e-3],["u",1e-6],["n",1e-9],["p",1e-12]];
function fmt(v){ if(v==null||!isFinite(v)) return "—"; const a=Math.abs(v);
  if(a!==0&&(a>=1e4||a<1e-3)){const e=Math.floor(Math.log10(a));const m=v/Math.pow(10,e);return m.toFixed(3)+"e"+e;}
  return (+v.toPrecision(4)).toString(); }
function unit(v){ if(v==null||!isFinite(v)) return "—"; const a=Math.abs(v);
  for(const [s,sc] of [["g",1e9],["meg",1e6],["k",1e3]]){ if(a>=sc*0.9995) return (v/sc).toPrecision(3)+s; }
  if(a>=0.9995||a===0) return (+v.toPrecision(3)).toString();
  for(const [s,sc] of [["m",1e-3],["u",1e-6],["n",1e-9],["p",1e-12]]){ if(a>=sc*0.9995) return (v/sc).toPrecision(3)+s; }
  return (v*1e12).toPrecision(3)+"f"; }
function mfmt(k,v){ if(v==null||!isFinite(v)) return "—";
  if(/_db$/.test(k)) return v.toFixed(2)+" dB";
  if(/_deg$/.test(k)) return v.toFixed(1)+"°";
  if(/_hz$/.test(k)){ const a=Math.abs(v); if(a>=1e9) return (v/1e9).toFixed(2)+" GHz"; if(a>=1e6) return (v/1e6).toFixed(1)+" MHz"; if(a>=1e3) return (v/1e3).toFixed(1)+" kHz"; return v.toFixed(0)+" Hz"; }
  if(/_mw$/.test(k)) return (v*1e3).toFixed(2)+" mW";
  if(/_uw$/.test(k)) return v.toFixed(0)+" µW";
  if(/_mv$/.test(k)) return v.toFixed(0)+" mV";
  if(/_pct$/.test(k)) return v.toFixed(1)+"%";
  return fmt(v); }
let last=null;
function draw(h){
  document.getElementById("live").innerHTML = "实时 · 每 1 s 轮询 · <b>"+new Date().toLocaleTimeString()+"</b>";
  document.getElementById("meta").textContent =
    [h.title, h.path, h.process, "开始于 "+h.started, (h.steps||[]).length+" 步"].filter(Boolean).join(" · ");
  const steps=(h.steps||[]).filter(s=>s.ok!==false);
  const goals=h.goals||{};
  // KPI
  const lastS=steps[steps.length-1];
  document.getElementById("kpis").innerHTML = Object.keys(goals).map(k=>{
    const g=goals[k], v=lastS&&lastS.goals&&lastS.goals[k]?lastS.goals[k].value:null;
    const ok=lastS&&lastS.goals&&lastS.goals[k]?lastS.goals[k].ok:null;
    const sym={min:"≥",max:"≤",target:"="}[g.op];
    return `<div class="kpi${ok===false?" bad":""}"><p class="l">${k} ${sym} ${mfmt(k,g.value)}</p>
      <p class="v">${mfmt(k,v)}</p><p class="s">${ok===null?"待测":(ok?"达标":"未达标")}</p></div>`;
  }).join("");
  // 轨迹图
  const W=560,H=260,L=64,R=16,T=24,B=42,pw=W-L-R,ph=H-T-B;
  const mks=Object.keys(goals); const series=mks.map((k,i)=>({k,pts:steps.map((s,j)=>[j+1,(s.metrics||{})[k]]).filter(p=>p[1]!=null),i}));
  const all=series.flatMap(s=>s.pts.map(p=>p[1]));
  let refs=Object.entries(goals).map(([k,g])=>[k,g.value]);
  let y0=Math.min(...all,...refs.map(r=>r[1])), y1=Math.max(...all,...refs.map(r=>r[1]));
  if(!isFinite(y0)){y0=0;y1=1;} if(y1-y0<1e-12){y1=y0+1;}
  const pad=.1*(y1-y0); y0-=pad;y1+=pad;
  const n=Math.max(steps.length,2);
  const X=v=>L+(v-0.5)/n*pw, Y=v=>T+ph-(v-y0)/(y1-y0)*ph;
  const ty=v=>{const a=Math.abs(v);return (a>=1e4||a<1e-3&&a!==0)?v.toExponential(1):(+v.toPrecision(3)).toString();};
  let o=`<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="目标轨迹"><title>目标轨迹</title>`;
  o+=`<rect class="frame" x="${L}" y="${T}" width="${pw}" height="${ph}"/>`;
  for(let i=0;i<=4;i++){const yy=T+ph*i/4;o+=`<line class="gridl" x1="${L}" y1="${yy}" x2="${L+pw}" y2="${yy}"/>`;
    o+=`<text class="lab" x="${L-8}" y="${yy+4}" text-anchor="end">${ty(y1-(y1-y0)*i/4)}</text>`;}
  for(let j=1;j<=n;j++){if(n>12&&j%Math.ceil(n/10)!==0&&j!==n)continue;const xx=X(j);
    o+=`<line class="gridl" x1="${xx}" y1="${T}" x2="${xx}" y2="${T+ph}"/><text class="lab" x="${xx}" y="${T+ph+16}" text-anchor="middle">${j}</text>`;}
  const COL=["var(--s1)","var(--s2)","#7928ca","#0a72ef","#666"];
  refs.forEach(([k,v],i)=>{const yy=Y(v);if(yy>T&&yy<T+ph)o+=`<line class="ref" x1="${L}" y1="${yy}" x2="${L+pw}" y2="${yy}"/>`;
    o+=`<text class="lab" x="${L+pw-4}" y="${yy-4}" text-anchor="end">目标：${mfmt(k,v)}</text>`;});
  series.forEach((s,si)=>{ if(s.pts.length===0)return;
    o+=`<path class="ln" style="stroke:${COL[si%4]}" d="${s.pts.map((p,q)=>(q?"L":"M")+X(p[0]).toFixed(1)+" "+Y(p[1]).toFixed(1)).join(" ")}"/>`;
    o+=s.pts.map(p=>`<circle cx="${X(p[0]).toFixed(1)}" cy="${Y(p[1]).toFixed(1)}" r="3" fill="${COL[si%4]}"/>`).join("");});
  o+=`</svg>`; document.getElementById("chart").innerHTML=o;
  // 数值表
  const bounds={}; (h.bounds||[]).forEach(b=>bounds[b.name]=b);
  const rows=(h.names||[]).map(nm=>{const b=bounds[nm]||{};const v=lastS&&lastS.values?lastS.values[nm]:null;
    const p=lastS&&lastS.proposal?lastS.proposal[nm]:null;const chg=p!=null&&v!=null&&Math.abs(p-v)>1e-12*Math.max(1,Math.abs(v));
    return `<tr><td>${nm}${(h.locked||[]).includes(nm)?"（锁定）":""}</td><td>${v==null?"—":unit(v)}</td>
      <td>${b.lo!=null?unit(b.lo)+" ~ "+unit(b.hi):""}</td>
      <td class="${chg?"bad":""}">${chg?("建议 "+unit(p)):""}</td></tr>`;}).join("");
  document.getElementById("vals").innerHTML=`<caption>当前数值（范围 · 最近建议）</caption><thead><tr><th>变量</th><th>当前</th><th>范围</th><th>建议</th></tr></thead><tbody>${rows}</tbody>`;
  const w=(lastS&&lastS.why||[]);
  document.getElementById("why").innerHTML=`<caption>第 ${steps.length} 步${lastS&&lastS.accepted?"（已采纳）":"（仅建议）"}：${lastS&&lastS.unmet&&lastS.unmet.length?("未达标 "+lastS.unmet.join(", ")):"全部达标"}</caption>
    <tbody><tr><td class="note">${w.length?w.join("\n"):"—"}</td></tr></tbody>`;
}
function poll(){ fetch("iterations.json",{cache:"no-store"}).then(r=>r.json()).then(h=>{ if(JSON.stringify(h)!==last){last=JSON.stringify(h);draw(h);} })
  .catch(()=>{document.getElementById("live").textContent="服务未响应，稍后重试…";}); }
poll(); setInterval(poll,1000);
</script>
</body>
</html>
"""

_ITER_FRAG = r"""<div id="cml-loop" style="font-family:'Segoe UI','Microsoft YaHei UI',sans-serif;font-size:13px;color:var(--foreground)">
<p style="margin:0 0 6px;font-weight:600">设计循环 — 迭代轨迹（片段为快照；实时浮窗见 localhost 链接）</p>
<div id="cml-loop-body" aria-live="polite">加载中…</div>
</div>
"""
