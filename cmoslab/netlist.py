"""网表解析：SPICE 与 Spectre 两种写法 → 参数化电路 → 代入变量 → 数值电路。

支持：MOS（4 端或 3 端）、R、C、L、独立源、受控源（E/G/F/H）、Spectre ``port``、
``.param`` 表达式、每元件 ``tune`` 标记、匹配组 ``group``、``.subckt`` 层次（展平）、
``.model`` 一级模型覆盖、``.cmfb`` 理想共模反馈。
Spectre 网表里的 ``include``、``save``、分析语句会被跳过并记录在 ``Netlist.skipped``。

引擎里不写任何针对某种拓扑的公式：拓扑只影响命名和解释。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from . import expr as E
from .process import Process, load as _load_process
from .units import num, try_value

GROUND = "0"
GROUND_NAMES = {"0", "gnd"}
TUNE_FLAGS = {"tune", "fixed", "lock", "log"}
TUNE_KVS = {"tune", "min", "max", "unit", "label", "group", "log", "fixed", "lock"}
_PRIM_KIND = {"resistor": "R", "capacitor": "C", "inductor": "L", "vsource": "V", "isource": "I",
              "vcvs": "E", "vccs": "G", "cccs": "F", "ccvs": "H"}
_SKIP_NAMES = {"simulator", "global", "save", "saveoptions", "ic", "include", "ahdl_include", "model",
               "statistics", "distrib", "vary", "sensitivities", "checks", "assert", "verify", "trigger",
               "measure", "line", "boundstep", "relop", "reliability", "age", "info", "simulatoroptions",
               "inlinesubckt", "endsubckt", "call", "connect", "defsubckt", "enddefsubckt", "numpyoutput",
               "structdef", "endstructdef", "datapath", "folder", "snapdir", "reference"}
_SKIP_KEYWORDS = {"ac", "dc", "tran", "noise", "stb", "sp", "xf", "xfp", "pss", "pac", "pxf", "pdisto", "qac",
                  "qpa", "qpss", "qpnoise", "hb", "harmonic", "dcop", "dcopinfo", "options", "envlp", "info",
                  "sensitivity", "dcmatch", "acmatch", "rapid", "sampling", "envelope", "mixedmode", "pss", "stb",
                  "qsampling", "qpsampling", "tpa", "pstb", "ptxf", "pperturb", "pxf", "pacv", "svdc", "svac",
                  "acdc", "lpnoise", "mfsmatch", "match", "devparam", "parametc", "montecarlo", "worstcase",
                  "yield", "cmmatch", "cmrapid", "sweep", "mds", "output", "setplot", "plot", "print", "let",
                  "run", "write", "set", "alter", "altergroup", "results", "select", "getascii", "psfversion",
                  "flatline", "flex", "balance", "nodeset", "initial", "cmodel", "option", "options"}
_MOS_KEYS = {"w": "w", "l": "l", "nf": "nf", "m": "m", "ad": "ad", "as": "as", "pd": "pd", "ps": "ps"}
_KV_END = re.compile(r"[A-Za-z_]\w*[\.\w]*=")
_IDENT = re.compile(r"[A-Za-z_]\w*[\.\w]*")
_TRUE = {"", "1", "true", "yes", "on", "y", "t"}


def _flag(kvs: dict, flags, name: str) -> bool:
    """tune 子句里的开关：单独出现为真；写成 ``name=false`` / ``0`` / ``no`` 时为假。"""
    v = _flag_opt(kvs, flags, name)
    return v is True


def _flag_opt(kvs: dict, flags, name: str):
    """同 :func:`_flag`，但没提到时返回 None（用来区分“没说”和“说 false”）。"""
    v = kvs.get(name)
    if v is not None:
        return str(v).strip().lower() in _TRUE
    return True if name in flags else None


_OP_MAP = {">=": "min", "≥": "min", "min": "min", ">": "min", "=>": "min",
           "<=": "max", "≤": "max", "max": "max", "<": "max", "=<": "max",
           "=": "target", "~": "target", "target": "target", "==": "target"}


class NetlistError(ValueError):
    def __init__(self, msg: str, line: int | None = None):
        self.line = line
        super().__init__(f"第 {line} 行：{msg}" if line else msg)


# ---------------------------------------------------------------- 数据结构
@dataclass
class Var:
    """可调变量。``locked`` 为真表示用户固定、优化器不动它。"""
    name: str
    value: float
    lo: float | None = None
    hi: float | None = None
    log: bool = True
    locked: bool = False
    unit: str = ""
    label: str = ""

    def to_dict(self) -> dict:
        return {"name": self.name, "value": self.value, "lo": self.lo, "hi": self.hi, "log": self.log,
                "locked": self.locked, "unit": self.unit, "label": self.label or self.name}


@dataclass
class PElem:
    """参数化元件：参数是表达式字符串。kind ∈ M R C L V I E G F H。"""
    kind: str
    name: str
    nodes: list[str]
    params: dict[str, str]
    model: str | None = None
    line: int = 0
    text: str = ""
    fixed: bool = False
    group: str = ""


@dataclass
class Subckt:
    name: str
    ports: list[str]
    params: dict[str, str]
    body: list[tuple[list[str], int, str]]


@dataclass
class Mos:
    name: str
    d: str
    g: str
    s: str
    b: str
    type: str            # nmos / pmos
    w: float
    l: float
    nf: float = 1.0
    m: float = 1.0
    ad: float | None = None
    as_: float | None = None
    pd: float | None = None
    ps: float | None = None
    model: str = ""


@dataclass
class Elem:
    kind: str            # R C L V I E G F H
    name: str
    nodes: list[str]
    value: float = 0.0   # R / C / L
    dc: float = 0.0
    ac: float = 0.0
    acphase: float = 0.0
    gain: float = 0.0
    vname: str = ""      # F / H 的控制电压源
    model: str = ""


@dataclass
class Circuit:
    """代入变量后的数值电路，供直流与小信号引擎使用。节点名一律小写，地是 "0"。"""
    title: str
    moses: list[Mos]
    elems: list[Elem]
    nodes: list[str]
    outs: list[str]
    inps: list[str]
    cmfb: list[dict]
    beta: float = 1.0
    supply: list[str] = field(default_factory=list)
    goals: dict = field(default_factory=dict)
    options: dict = field(default_factory=dict)
    process_name: str | None = None
    tech: str | None = None
    params: dict = field(default_factory=dict)
    ic: dict = field(default_factory=dict)
    inps_auto: bool = False          # 输入源是自动识别的（网表里没写 .in）

    def idx(self, node: str) -> int | None:
        """节点下标；地返回 None。"""
        return None if node in GROUND_NAMES else self._nmap[node]

    @property
    def n(self) -> int:
        return len(self.nodes)

    def elem(self, name: str) -> Elem:
        return self._emap[name.lower()]

    def mos(self, name: str) -> Mos:
        return self._mmap[name.lower()]

    def finalize(self) -> "Circuit":
        self._nmap = {nm: i for i, nm in enumerate(self.nodes)}
        self._emap = {e.name.lower(): e for e in self.elems}
        self._mmap = {m.name.lower(): m for m in self.moses}
        return self

    def vsources(self) -> list[Elem]:
        return [e for e in self.elems if e.kind == "V"]

    def connected(self, node: str) -> list[str]:
        """连到某节点的元件名，用于说明和报错。"""
        out = [m.name for m in self.moses if node in (m.d, m.g, m.s, m.b)]
        return out + [e.name for e in self.elems if node in e.nodes]

    def input_pairs(self) -> list[tuple[str, str, str | None]]:
        """输入端口列表：(正节点, 负节点, 源名或 None)。"""
        out = []
        for x in self.inps:
            try:
                src = self.elem(x)
                out.append((src.nodes[0], src.nodes[1], src.name))
            except KeyError:
                if x in self._nmap:
                    out.append((x, GROUND, None))
        return out

    def output_pair(self) -> tuple[str, str]:
        outs = self.outs
        if not outs:
            for cand in ("out", "vout", "vo", "output", "outp"):
                if cand in self._nmap:
                    outs = [cand]
        if not outs:
            raise NetlistError("没有指定输出节点：用 .out <节点> 指定")
        return (outs[0], outs[1]) if len(outs) >= 2 else (outs[0], GROUND)


@dataclass
class Netlist:
    title: str
    text: str
    elems: list[PElem]
    params: dict[str, float]
    variables: dict[str, Var]
    outs: list[str]
    inps: list[str]
    cmfb: list[dict]
    beta: float = 1.0
    supply: list[str] = field(default_factory=list)
    goals: dict = field(default_factory=dict)
    options: dict = field(default_factory=dict)
    process_name: str | None = None
    tech: str | None = None
    process_obj: object = None            # 解析网表时用的工艺卡（有就记住，分析时不必再传）
    models: list = field(default_factory=list)
    ic: dict = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    inps_auto: bool = False          # 输入源是自动识别的（网表里没写 .in）

    # ---------- 变量操作 ----------
    def canon(self, name: str) -> str:
        """参数名的规范写法。参数名按原样保存（元件名带大小写），查找时不分大小写。"""
        if name in self.params:
            return name
        low = str(name).lower()
        for k in self.params:
            if k.lower() == low:
                return k
        raise KeyError(f"没有参数 {name!r}；现有：{', '.join(sorted(self.params))}")

    def set_param(self, name: str, value: float) -> None:
        name = self.canon(name)
        self.params[name] = float(value)
        if name in self.variables:
            self.variables[name].value = float(value)

    def make_variable(self, name: str, lo=None, hi=None, log=None, locked=False, unit="") -> Var:
        """把已有参数提升为可调变量。"""
        name = self.canon(name)
        v = self.variables.get(name)
        if v is None:
            v = Var(name=name, value=self.params[name])
            self.variables[name] = v
        if lo is not None:
            v.lo = float(lo)
        if hi is not None:
            v.hi = float(hi)
        if log is not None:
            v.log = bool(log)
        v.locked = bool(locked)
        if unit:
            v.unit = unit
        return v

    def depends(self, elem_name: str) -> list[str]:
        pe = next((e for e in self.elems if e.name.lower() == elem_name.lower()), None)
        if pe is None:
            return []
        out: set[str] = set()
        for v in pe.params.values():
            out |= E.names(v)
        return sorted(out & set(self.variables))

    def resolve_process(self, process=None):
        """分析用的工艺卡：调用时给的 → 解析网表时用的 → ``.process`` 指定的 → 默认。"""
        if process is not None:
            return process
        if self.process_obj is not None:
            return self.process_obj
        return _load_process(self.process_name)

    # ---------- 求值 ----------
    def resolve(self, values: dict | None = None, process: Process | None = None) -> Circuit:
        ns = dict(self.params)
        process = process or Process()
        if values:
            for k, v in values.items():
                ns[self.canon(k)] = float(v)
        moses: list[Mos] = []
        elems: list[Elem] = []
        nodes: set[str] = set()

        def norm(x: str) -> str:
            x = x.lower()
            if x in GROUND_NAMES:
                return GROUND
            nodes.add(x)
            return x

        for pe in self.elems:
            try:
                p = {k: (v if k == "vname" else E.evaluate(v, ns)) for k, v in pe.params.items()}
            except E.ExprError as exc:
                raise NetlistError(f"{pe.name}: {exc}", pe.line) from exc
            except ZeroDivisionError:
                raise NetlistError(f"{pe.name}: 表达式除以零", pe.line) from None
            nd = [norm(x) for x in pe.nodes]
            if pe.kind == "M":
                if len(nd) == 3:
                    nd.append(nd[2])
                t = str(pe.model or p.get("type", "")).lower()
                if process and process.mos_type(t) is not None:
                    t = process.mos_type(t)
                elif t not in ("nmos", "pmos"):
                    t = (process.mos_type(t) if process else None) or t
                if t not in ("nmos", "pmos"):
                    raise NetlistError(f"{pe.name}: 认不出 MOS 类型 {pe.model!r}（写 NMOS/PMOS 或在工艺卡别名里登记）", pe.line)
                for key in ("w", "l"):
                    if key not in p:
                        raise NetlistError(f"{pe.name}: MOS 必须给出 {key.upper()}", pe.line)
                    if p[key] <= 0:
                        raise NetlistError(f"{pe.name}: {key.upper()} 必须为正", pe.line)
                moses.append(Mos(name=pe.name, d=nd[0], g=nd[1], s=nd[2], b=nd[3], type=t, w=p["w"], l=p["l"],
                                 nf=max(1.0, p.get("nf", 1.0)), m=max(1.0, p.get("m", 1.0)), ad=p.get("ad"),
                                 as_=p.get("as"), pd=p.get("pd"), ps=p.get("ps"), model=pe.model or ""))
            else:
                e = Elem(kind=pe.kind, name=pe.name, nodes=nd, value=p.get("value", 0.0), dc=p.get("dc", 0.0),
                         ac=p.get("ac", 0.0), acphase=p.get("acphase", 0.0), gain=p.get("gain", 0.0),
                         vname=str(p.get("vname", "")), model=pe.model or "")
                # R = 0 视为短路，C = 0 视为开路，L = 0 视为短路，在引擎里处理
                if e.kind in ("R", "C", "L") and e.value < 0:
                    raise NetlistError(f"{pe.name}: {e.kind} 的值不能为负", pe.line)
                if e.kind in ("E", "G", "F", "H") and e.nodes and e.kind in ("E", "G") and len(e.nodes) != 4:
                    raise NetlistError(f"{pe.name}: 受控源 E/G 需要 4 个节点（out+ out- ctrl+ ctrl-）", pe.line)
                elems.append(e)

        circ = Circuit(title=self.title, moses=moses, elems=elems, nodes=sorted(nodes), outs=list(self.outs),
                       inps=self._inputs(moses, elems), cmfb=[dict(c) for c in self.cmfb], beta=self.beta,
                       supply=[s.lower() for s in self.supply], goals=dict(self.goals), options=dict(self.options),
                       process_name=self.process_name, tech=self.tech, params=dict(ns), ic=dict(self.ic))
        circ.inps_auto = self.inps_auto
        return circ.finalize()

    def _inputs(self, moses: list[Mos], elems: list[Elem]) -> list[str]:
        """有效的输入源名。``.in`` 里可以写源名，也可以写节点名（取驱动该节点的电压源）。
        没写 ``.in``：先取带 AC 的电压源；一个也没有就取直接驱动 MOS 栅极的电压源（驱动输出节点的不算）。"""
        vs = [e for e in elems if e.kind == "V"]
        out = []
        self.inps_auto = False
        for x in self.inps:
            src = next((e for e in vs if e.name.lower() == x), None) or next((e for e in vs if x in e.nodes), None)
            if src is None:
                self.warnings.append(f".in 里的 {x!r} 既不是电压源，也不是某个电压源驱动的节点，已忽略")
            elif src.name not in out:
                out.append(src.name)
        if out:
            return out
        ac = [e.name for e in vs if abs(e.ac) > 0]
        if ac:
            self.inps_auto = True
            return ac
        gates = {m.g for m in moses}
        outs = {o.lower() for o in self.outs}
        cand = [e.name for e in vs if any(n.lower() in gates and n.lower() not in outs for n in e.nodes)]
        sig = [n for n in cand if not _is_bias_name(n)]       # vb2 / vbias / vcm / vref 这类偏置源不算信号输入
        self.inps_auto = True
        return sig or cand

    # ---------- 导出 ----------
    def export_text(self, values: dict | None = None) -> str:
        """把当前参数值写回网表文本。"""
        vals = dict(self.params)
        if values:
            vals.update(values)
        out = []
        for ln in self.text.splitlines():
            m = re.match(r"^\s*\.param\s+(.*)$", ln, re.I)
            if m:
                new = []
                for x in m.group(1).split():
                    mm = re.match(r"^([A-Za-z_]\w*)=(.+)$", x)
                    new.append(f"{mm.group(1)}={num(vals[mm.group(1)], 6)}" if mm and mm.group(1) in vals else x)
                out.append(".param " + " ".join(new))
            else:
                out.append(ln)
        return "\n".join(out) + "\n"

    def describe(self) -> dict:
        return {
            "title": self.title,
            "elements": [{"name": e.name, "kind": e.kind, "nodes": list(e.nodes), "model": e.model,
                          "params": {k: self.params.get(v, v) if v in self.params else v for k, v in e.params.items()},
                          "fixed": e.fixed, "group": e.group} for e in self.elems],
            "params": dict(self.params),
            "variables": [v.to_dict() for v in self.variables.values()],
            "inputs": list(self.inps), "outputs": list(self.outs), "beta": self.beta,
            "cmfb": list(self.cmfb), "supply": list(self.supply), "goals": dict(self.goals),
            "options": dict(self.options), "process": self.process_name, "tech": self.tech,
            "skipped": list(self.skipped), "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------- 文本级工具
def _strip_comment(line: str) -> str:
    out, i, q = [], 0, ""
    while i < len(line):
        c = line[i]
        if q:
            out.append(c)
            if c == q:
                q = ""
        elif c in "\"'":
            q = c
            out.append(c)
        elif line.startswith("//", i):
            break
        elif line.startswith("/*", i):
            j = line.find("*/", i + 2)
            if j < 0:
                break
            i = j + 2
            continue
        else:
            out.append(c)
        i += 1
    return "".join(out)


def normalize(text: str) -> str:
    """合并续行：行尾 ``\\``（Cadence 导出网表的折行，可连续多行）与 ``+`` 开头的 SPICE 续行；保留注释和空行。"""
    out: list[str] = []
    pend = ""
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n") + [""]:
        st = raw.strip()
        if pend:
            pend = pend + " " + st
        elif st:
            pend = raw.rstrip()
        else:
            continue
        if pend.rstrip().endswith("\\"):                     # 还没折完
            pend = pend.rstrip()[:-1].rstrip()
            continue
        st = pend.strip()
        pend = ""
        if st.startswith("+") and out and not out[-1].lstrip().startswith(("*", "//")):
            out[-1] = out[-1].rstrip() + " " + st[1:].strip()
        else:
            out.append(raw if not st else st)
    return "\n".join(out)


def _logical(text: str) -> list[tuple[int, str]]:
    out = []
    for i, raw in enumerate(text.split("\n"), 1):
        s = _strip_comment(raw).strip()
        if not s or s[0] in "*#" or s.startswith("//"):
            continue
        first = s.split(None, 1)[0].lower()
        if first in ("subckt", "ends", "parameters", "parameter"):   # Cadence 导出网表的裸关键字（不带点）
            s = "." + s
        s = re.sub(r"=\s*\(\s*([0-9.]+(?:[eE][-+]?\d+)?[a-zA-Zµμ]*|[A-Za-z_]\w*)\s*\)", r"=\1", s)   # 纯数值括号分组：w=(72u) → w=72u；含运算的 (1.8-vb) 保留
        out.append((i, s))
    return out


def _split(line: str) -> list[str]:
    toks, cur, i, n = [], "", 0, len(line)
    while i < n:
        c = line[i]
        if c in "\"'":
            j = line.find(c, i + 1)
            cur += line[i:] if j < 0 else line[i:j + 1]
            i = n if j < 0 else j + 1
            continue
        if c == "{":
            j = line.find("}", i + 1)
            cur += line[i:] if j < 0 else line[i:j + 1]
            i = n if j < 0 else j + 1
            continue
        if c == "(":
            if cur.endswith("=") or cur == "":                # 参数值里的括号：R=(1.8-vb)/1u、w=(72u) 不拆
                cur += c
            else:
                toks += [cur] if cur else []
                toks.append("(")
                cur = ""
        elif c == ")":
            if "(" in cur:                                    # 同上：括号从 = 之后就是值的一部分
                cur += c
            else:
                toks += [cur] if cur else []
                toks.append(")")
                cur = ""
        elif c.isspace():
            toks += [cur] if cur else []
            cur = ""
        else:
            cur += c
        i += 1
    if cur:
        toks.append(cur)
    out: list[str] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if _KV_END.fullmatch(t) and i + 1 < len(toks):
            out.append(t + toks[i + 1])
            i += 2
            continue
        if t == "=" and out and _IDENT.fullmatch(out[-1]) and i + 1 < len(toks):
            out[-1] = out[-1] + "=" + toks[i + 1]
            i += 2
            continue
        out.append(t)
        i += 1
    return out


def _unq(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] in "\"'" and s[-1] == s[0]:
        return s[1:-1]
    return s


def _tail(tokens: list[str], lower: bool = True) -> tuple[dict[str, str], list[str]]:
    """把节点之后的记号拆成 key=value 与裸记号。元件参数键不分大小写，.param 名字保留大小写。"""
    kvs: dict[str, str] = {}
    bare: list[str] = []
    for t in tokens:
        if "=" in t and not t.startswith("=") and not t.startswith("{"):
            k, v = t.split("=", 1)
            kvs[k.lower() if lower else k] = _unq(v)
        else:
            bare.append(t)
    return kvs, bare


def _is_bias_name(name: str) -> bool:
    """按名字猜是不是偏置源：VB2、VBIAS、VCM、VREF、IB1 ……（去掉开头的 v/i 后以 b / bias / cm / ref 开头）。"""
    s = name.strip().lower().lstrip("vi")
    return s.startswith(("b", "bias", "cm", "ref", "cas", "cn", "cp"))


def _is_value(t: str) -> bool:
    return t.startswith("{") or try_value(t) is not None


def _guess_unit(param: str = "", name: str = "") -> str:
    """按参数名或变量名猜单位，只用于显示和“对数/线性”的默认选择。"""
    p, n = (param or "").lower(), name.lower()
    if p in ("w", "l", "ad", "as", "pd", "ps"):
        return "m"
    if p == "value":
        return "F" if n[:1] == "c" else "Ω"
    if p == "dc":
        return "A" if n[:1] == "i" else "V"
    if n[:1] == "v":
        return "V"
    if re.match(r"^(cc|cload|c\d|c_)", n) or "cap" in n:
        return "F"
    if re.match(r"^(rz|r\d|r_|rload)", n):
        return "Ω"
    if re.match(r"^(i|iss|itail|ib|ibias)", n):
        return "A"
    if re.match(r"^(w|l)[a-z0-9_]*$", n):
        return "m"
    return ""


# ---------------------------------------------------------------- 解析器
class _Parser:
    def __init__(self, process: Process | None = None, base_dir: str | None = None):
        self.process = process or Process()
        self.process_given = process is not None
        self.base_dir = base_dir

    def parse(self, text: str, name: str = "netlist") -> Netlist:
        text = normalize(text)
        self.nl = Netlist(title=name, text=text, elems=[], params={}, variables={}, outs=[], inps=[], cmfb=[],
                          process_name=None)
        if self.process_given:
            self.nl.process_obj = self.process
        self._emap: dict[str, PElem] = {}
        self._subckts: dict[str, Subckt] = {}
        self._in_goals = False
        lines = _logical(text)
        self._collect_subckts(lines)
        self._walk(lines, (), "")
        return self.nl

    # ---- 子电路定义（两遍：先收集再展开）----
    def _collect_subckts(self, lines) -> None:
        i = 0
        while i < len(lines):
            ln, s = lines[i]
            toks = _split(s)
            if toks and toks[0].lower() == ".subckt":
                sub_name, ports, params, body = None, [], {}, []
                for t in toks[1:]:
                    if t in ("(", ")"):
                        continue
                    if "=" in t and not t.startswith("="):
                        k, v = t.split("=", 1)
                        params[k.lower()] = v
                    elif sub_name is None:
                        sub_name = t.lower()
                    else:
                        ports.append(t.lower())
                i += 1
                while i < len(lines) and not lines[i][1].lower().startswith(".ends"):
                    body.append((_split(lines[i][1]), lines[i][0], lines[i][1]))
                    i += 1
                if sub_name is None:
                    raise NetlistError(".subckt 缺少名字", ln)
                self._subckts[sub_name] = Subckt(sub_name, ports, params, body)
            i += 1

    # ---- 语句遍历。scopes 是由外到内的作用域链，prefix 是实例名前缀 ----
    def _walk(self, lines, scopes: tuple, prefix: str) -> None:
        skip_sub = False
        for ln, s in lines:
            if skip_sub:                       # 顶层遇到 .subckt 定义：正文已由 _collect_subckts 收集，跳到 .ends
                if s.lower().startswith(".ends"):
                    skip_sub = False
                continue
            toks = _split(s)
            if not toks:
                continue
            head = toks[0]
            if head.startswith("."):
                if head.lower() == ".subckt":
                    skip_sub = True
                    continue
                if head.lower() == ".ends":
                    continue
                if not prefix:
                    self._directive(toks, ln, s)
                continue
            if self._in_goals:
                self._goal(toks, ln)
                continue
            self._statement(toks, ln, s, scopes, prefix)

    # ---- 判定元件类型 ----
    def _mos_model(self, t: str) -> bool:
        tl = t.lower()
        return tl not in TUNE_FLAGS and (tl in ("nmos", "pmos") or self.process.mos_type(t) is not None)

    def _statement(self, toks, ln, s, scopes, prefix) -> None:
        head = toks[0]
        rest = toks[1:]
        paren_nodes, tail = None, rest
        if rest and rest[0] == "(":
            if ")" not in rest:
                raise NetlistError("括号没有闭合", ln)
            j = rest.index(")")
            paren_nodes, tail = rest[1:j], rest[j + 1:]
        kvs, bare = _tail(tail)
        kind = None
        if head.lower() in _SKIP_NAMES:
            self.nl.skipped.append(f"{head}（{s[:50]}）")
            return
        if bare and bare[0].lower() in self._subckts and (paren_nodes is not None or len(bare) == 1):
            kind = "X"
        elif paren_nodes is not None and len(paren_nodes) >= 3 and any(self._mos_model(t) for t in bare):
            kind = "M"
        elif head[0].upper() in "MRCLVIEGFHX":
            kind = head[0].upper()
            if kind != "M" and paren_nodes is None and len(bare) > 4 and self._mos_model(bare[4]):
                kind = "M"      # 名字不以 M 开头却按 SPICE 写法给了 4 节点 + 模型
            if paren_nodes is not None and kind not in ("M",) and not self._fits(kind, paren_nodes, bare):
                kind = None
        if kind is None:
            prim = next((t.lower() for t in bare if t.lower() in _PRIM_KIND or t.lower() == "port"), None)
            if prim == "port":
                kind = "PORT"
            elif prim:
                kind = _PRIM_KIND[prim]
            elif head.lower() in _SKIP_NAMES or any(t.lower() in _SKIP_KEYWORDS for t in toks[1:3]):
                self.nl.skipped.append(f"{head}（{s[:50]}）")
                return
            else:
                raise NetlistError(f"认不出元件或语句：{s[:70]}", ln)
        if kind == "X":
            self._instantiate(toks, ln, s, scopes, prefix, paren_nodes, kvs, bare)
        elif kind == "PORT":
            self._port(head, ln, s, scopes, prefix, paren_nodes, bare, kvs)
        else:
            self._element(kind, head, ln, s, scopes, prefix, paren_nodes, kvs, bare)

    def _fits(self, kind: str, nodes: list, bare: list) -> bool:
        """Spectre 括号写法：按节点数核对首字母判断是否合理。"""
        need = {"R": 2, "C": 2, "L": 2, "V": 2, "I": 2, "E": 4, "G": 4, "F": 2, "H": 2}.get(kind)
        return need is not None and len(nodes) == need

    # ---- 普通元件 ----
    def _element(self, kind, name, ln, s, scopes, prefix, paren_nodes, kvs, bare) -> None:
        nodes = list(paren_nodes) if paren_nodes is not None else []
        rem = list(bare)
        model = None
        params: dict[str, str] = {}
        flags = {b.lower() for b in bare if b.lower() in TUNE_FLAGS} | {k for k in kvs if k in ("tune", "lock")}
        if kind == "M":
            if paren_nodes is None:
                idx = next((i for i, t in enumerate(bare[:5]) if i >= 3 and self._mos_model(t)), None)
                if idx is None and "type" in kvs:
                    idx = 4 if len(bare) >= 4 else 3
                if idx is None or len(bare) < idx:
                    raise NetlistError(f"{name}: MOS 要写 4 个节点（d g s b）加模型名，或 3 个节点加模型名", ln)
                nodes, model, rem = bare[:idx], bare[idx], bare[idx + 1:]
            else:
                for i, t in enumerate(bare):
                    if self._mos_model(t):
                        model, rem = t, bare[i + 1:]
                        break
                if model is None:
                    model = kvs.get("type")
                if model is None:
                    raise NetlistError(f"{name}: 括号后要跟 MOS 模型名（n18/p18/NMOS/PMOS）", ln)
            params = {_MOS_KEYS[k]: v for k, v in kvs.items() if k in _MOS_KEYS}
            flags |= {b.lower() for b in rem if b.lower() in TUNE_FLAGS}
        elif kind in ("R", "C", "L"):
            if paren_nodes is None:
                nodes, rem = bare[:2], bare[2:]
            val = None
            for t in rem:
                if _is_value(t) and val is None:
                    val = t
                elif t.lower() not in TUNE_FLAGS and model is None:
                    model = t
            if val is None:
                val = next((kvs[k] for k in ("r", "c", "l", "value") if k in kvs), None)
            if val is None:
                raise NetlistError(f"{name}: 缺少元件值（写数值或 r=/c=/l=；PDK 电阻电容要显式给出 r=/c=）", ln)
            params = {"value": val}
        elif kind in ("V", "I"):
            if paren_nodes is None:
                nodes, rem = bare[:2], bare[2:]
            dc = ac = None
            i = 0
            while i < len(rem):
                t = rem[i]
                if _is_value(t) and dc is None:
                    dc = t
                elif kind == "V" and t.lower() == "ac" and i + 1 < len(rem) and _is_value(rem[i + 1]):
                    ac = rem[i + 1]
                    i += 1
                i += 1
            dc = dc if dc is not None else kvs.get("dc", "0")
            ac = ac if ac is not None else (kvs.get("mag") or kvs.get("ac") or "0")
            params = {"dc": dc, "ac": ac}
            if "acphase" in kvs or "phase" in kvs:
                params["acphase"] = kvs.get("acphase", kvs.get("phase", "0"))
            model = model or ("vsource" if kind == "V" else "isource")
        elif kind in ("E", "G"):
            if paren_nodes is None:
                nodes, rem = bare[:4], bare[4:]
            gain = next((t for t in rem if _is_value(t)), None)
            gain = gain if gain is not None else next((kvs[k] for k in ("gain", "gm", "ratio") if k in kvs), None)
            if gain is None or len(nodes) != 4:
                raise NetlistError(f"{name}: 受控源要写 out+ out- ctrl+ ctrl- 和增益", ln)
            params = {"gain": gain}
            model = "vcvs" if kind == "E" else "vccs"
        else:  # F / H
            if paren_nodes is None:
                nodes, rem = bare[:2], bare[2:]
            vname = next((t for t in rem if not _is_value(t) and t.lower() not in TUNE_FLAGS), "")
            gain = next((t for t in rem if _is_value(t)), None)
            gain = gain if gain is not None else kvs.get("gain", kvs.get("ratio"))
            if not vname or gain is None:
                raise NetlistError(f"{name}: 受控源要写 控制电压源名 和增益", ln)
            params = {"gain": gain, "vname": vname}
            model = "cccs" if kind == "F" else "ccvs"
        pe = PElem(kind=kind, name=prefix + name, nodes=[x.lower() for x in nodes], params=params, model=model,
                   line=ln, text=s, fixed=("fixed" in flags or "lock" in flags), group=kvs.get("group", ""))
        self._add(pe, scopes, flags, kvs, prefix)

    def _port(self, name, ln, s, scopes, prefix, paren_nodes, bare, kvs) -> None:
        """Spectre ``port`` = 理想源 + 串联电阻。"""
        nodes = list(paren_nodes) if paren_nodes is not None else bare[:2]
        if len(nodes) != 2:
            raise NetlistError(f"{name}: port 需要 2 个节点", ln)
        nodes = [x.lower() for x in nodes]
        inner = f"{prefix}{name}".replace(".", "_").lower() + "_int"
        self._add(PElem(kind="V", name=f"{prefix}V_{name}", nodes=[inner, nodes[1]],
                        params={"dc": kvs.get("dc", "0"), "ac": kvs.get("mag", kvs.get("ac", "0"))}, line=ln, text=s), scopes, set(), kvs, prefix)
        self._add(PElem(kind="R", name=f"{prefix}R_{name}", nodes=[nodes[0], inner],
                        params={"value": kvs.get("r", "50")}, line=ln, text=s), scopes, set(), kvs, prefix)

    # ---- 子电路实例 ----
    def _instantiate(self, toks, ln, s, scopes, prefix, paren_nodes, kvs, bare) -> None:
        name = toks[0]
        if paren_nodes is not None:
            nodes, sub_name = paren_nodes, (bare[0].lower() if bare else "")
        else:
            sub_name = bare[-1].lower() if bare else ""
            nodes = bare[:-1]
        sub = self._subckts.get(sub_name)
        if sub is None:
            raise NetlistError(f"{name}: 没有定义子电路 {sub_name!r}", ln)
        if len(nodes) != len(sub.ports):
            raise NetlistError(f"{name}: 子电路 {sub_name} 有 {len(sub.ports)} 个端口，实例给了 {len(nodes)} 个节点", ln)
        inst = prefix + name
        nmap = {}
        for p, n in zip(sub.ports, nodes):
            n = n.lower()
            nmap[p] = GROUND if n in GROUND_NAMES else n
        sc: dict[str, str] = dict(sub.params)
        for k, v in kvs.items():
            if k in TUNE_KVS or k in ("min", "max"):
                continue
            sc[k] = v
        body = []
        for btoks, bln, bs in sub.body:
            if btoks and btoks[0].lower() in (".param", ".params"):
                bk, _ = _tail(btoks[1:])
                sc.update({k: v for k, v in bk.items() if k not in TUNE_KVS})
            else:
                body.append((btoks, bln, bs))
        sc = E.resolve_scope(sc)
        # 实例级 tune：X1 (...) ota w=10u tune min=.. max=..
        spec = kvs.get("tune", "")
        if "tune" in kvs or any(b.lower() == "tune" for b in bare):
            for p in [x.lower() for x in spec.replace(",", " ").split() if x] or list(sc):
                if p not in sc:
                    continue
                vname = inst.replace(".", "__") + "__" + p
                if vname not in self.nl.params:
                    self.nl.params[vname] = E.evaluate(sc[p], self.nl.params)
                self._new_var(vname, kvs.get("min"), kvs.get("max"), _flag_opt(kvs, (), "log"),
                              _flag(kvs, (), "fixed") or _flag(kvs, (), "lock"), kvs.get("unit", _guess_unit(p)))
                sc[p] = vname
        inner_scopes = scopes + (sc,)
        self._walk([(bl, bs) for btoks, bl, bs in body], inner_scopes, inst + ".")
        # 端口之外的内部节点加上实例前缀：在 _add 里做不了，这里展开后再统一处理
        for pe in self.nl.elems:
            if pe.name.startswith(inst + "."):
                pe.nodes = [nmap.get(x, inst + "." + x) if x not in GROUND_NAMES else GROUND for x in pe.nodes]

    # ---- 登记元件 ----
    def _add(self, pe: PElem, scopes: tuple, flags: set, kvs: dict, prefix: str = "") -> None:
        # 作用域由内向外替换：内层参数先换成外层表达式，再一路换到全局
        for sc in reversed(scopes):
            for k in list(pe.params):
                pe.params[k] = E.substitute(pe.params[k], sc)
        if pe.kind in ("F", "H"):
            pe.params["vname"] = prefix + pe.params.get("vname", "")
        if pe.name.lower() in self._emap:
            raise NetlistError(f"元件名重复：{pe.name}", pe.line)
        self.nl.elems.append(pe)
        self._emap[pe.name.lower()] = pe
        if "tune" in flags:
            spec = kvs.get("tune", "")
            keys = [x.lower() for x in spec.replace(",", " ").split() if x]
            if not keys:
                keys = ["w", "l"] if pe.kind == "M" else (["value"] if pe.kind in ("R", "C", "L") else ["dc"])
            for p in keys:
                self._tune_param(pe, p, kvs, flags, scopes)

    def _tune_param(self, pe: PElem, p: str, kvs: dict, flags: set, scopes: tuple) -> None:
        key = _MOS_KEYS.get(p, p)
        if pe.kind in ("E", "G", "F", "H"):
            key = "gain"
        if key not in pe.params:
            raise NetlistError(f"{pe.name}: tune 指向不存在的参数 {p!r}", pe.line)
        vname = f"{pe.group}__{p}" if pe.group else f"{pe.name}__{p}"
        ns = self.nl.params
        try:
            cur = E.evaluate(pe.params[key], ns)
        except E.ExprError:
            raise NetlistError(f"{pe.name}: tune 之前要先给出 {p!r} 的数值", pe.line) from None
        if vname not in ns:
            ns[vname] = cur
            self._new_var(vname, kvs.get("min"), kvs.get("max"), _flag_opt(kvs, flags, "log"),
                          _flag(kvs, flags, "fixed") or _flag(kvs, flags, "lock"),
                          kvs.get("unit", _guess_unit(p, pe.name)), label=(pe.group + "." if pe.group else "") + p)
        pe.params[key] = vname

    def _new_var(self, name, lo, hi, log, locked, unit="", label="") -> None:
        ns = self.nl.params
        v = self.nl.variables.get(name)
        if v is None:
            v = Var(name=name, value=ns[name])
            self.nl.variables[name] = v
        if lo is not None:
            v.lo = E.evaluate(lo, ns)
        if hi is not None:
            v.hi = E.evaluate(hi, ns)
        if log is not None:                                  # 明确写了 log=true/false 就照办
            v.log = bool(log)
        elif unit == "V":                                    # 电压默认线性，其余默认对数
            v.log = False
        v.locked = v.locked or bool(locked)
        v.unit = unit or v.unit
        v.label = label or v.label

    # ---- 指令 ----
    def _directive(self, toks, ln, s) -> None:
        d = toks[0].lower()
        rest = toks[1:]
        nl = self.nl
        if d in (".param", ".params"):
            kvs, bare = _tail(rest, lower=False)
            flags = {b.lower() for b in bare} | {k.lower() for k in kvs}
            for k, v in kvs.items():
                if k.lower() in TUNE_KVS:
                    continue
                try:
                    val = E.evaluate(v, nl.params)
                except E.ExprError as exc:
                    raise NetlistError(str(exc), ln) from exc
                nl.params[k] = val
                if "tune" in flags:
                    self._new_var(k, kvs.get("min"), kvs.get("max"), _flag_opt(kvs, flags, "log"),
                                  _flag(kvs, flags, "fixed") or _flag(kvs, flags, "lock"), kvs.get("unit") or _guess_unit("", k))
        elif d == ".out":
            nl.outs += [t.lower() for t in rest if t not in ("(", ")")]
        elif d == ".in":
            nl.inps += [t.lower() for t in rest if t not in ("(", ")")]
        elif d == ".cmfb":
            kvs, _ = _tail(rest)
            if "sense" not in kvs or "drive" not in kvs:
                raise NetlistError(".cmfb 需要 sense=<输出节点> 和 drive=<偏置源>", ln)
            nl.cmfb.append({"sense": kvs["sense"].lower(), "target": kvs.get("target", "0"), "drive": kvs["drive"].lower()})
        elif d == ".goals":
            self._in_goals = True
        elif d == ".end":
            self._in_goals = False
        elif d == ".model":
            name = rest[0]
            kvs, _ = _tail(rest[2:])
            vals = {}
            for k, v in kvs.items():
                try:
                    vals[k] = try_value(v) if try_value(v) is not None else E.evaluate(v, nl.params)
                except E.ExprError:
                    continue
            nl.models.append((name, vals))
        elif d == ".process":
            nl.process_name = rest[0] if rest else None
        elif d == ".tech":
            nl.tech = rest[0] if rest else None
        elif d == ".beta":
            nl.beta = try_value(rest[0]) if rest else 1.0
        elif d == ".supply":
            nl.supply += [t.lower() for t in rest]
        elif d in (".option", ".options"):
            kvs, _ = _tail(rest)
            for k, v in kvs.items():
                nl.options[k] = try_value(v) if try_value(v) is not None else v
        elif d == ".title":
            nl.title = s[len(d):].strip()
        elif d == ".include":
            path = _unq(rest[0]) if rest else ""
            full = path if os.path.isabs(path) else os.path.join(self.base_dir or ".", path)
            if os.path.isfile(full):
                with open(full, encoding="utf-8", errors="replace") as f:
                    self._walk(_logical(normalize(f.read())), (), "")
            else:
                low = path.lower()
                if "smic18" in low or "ms018" in low:
                    nl.tech = nl.tech or "smic018"
                nl.skipped.append(f"include {path}")
        elif d == ".ic":
            kvs, _ = _tail(rest)
            nl.ic.update({k.lower(): try_value(v) for k, v in kvs.items() if try_value(v) is not None})
        elif d in (".end", ".ends", ".subckt"):
            pass
        elif d in (".ac", ".dc", ".op", ".tran", ".noise", ".tf", ".print", ".save", ".probe", ".plot", ".meas",
                   ".measure", ".control", ".endc", ".global", ".lib", ".temp", ".four", ".fft", ".ic", ".nodeset",
                   ".fourier", ".distributions", ".alter", ".endalter", ".step", ".func", ".if", ".endif", ".else"):
            nl.skipped.append(f"{d}")
        else:
            nl.skipped.append(f"{d}")

    def _goal(self, toks, ln) -> None:
        op, val = None, None
        name = toks[0].lower()
        if len(toks) >= 3:
            op, val = toks[1].lower(), try_value(toks[2])
        elif len(toks) == 2 and "=" in toks[1]:
            k, v = toks[1].split("=", 1)
            name, op, val = k.lower(), "target", try_value(v)
        if op not in _OP_MAP or val is None:
            raise NetlistError(f"目标写法：名称 >= 值（或 <= 值 / = 值）；收到 {toks}", ln)
        weight = try_value(toks[3]) if len(toks) > 3 else 1.0
        self.nl.goals[name] = {"op": _OP_MAP[op], "value": val, "weight": weight or 1.0}


# ---------------------------------------------------------------- 对外接口
def parse(text: str, name: str = "netlist", process: Process | None = None, base_dir: str | None = None) -> Netlist:
    return _Parser(process, base_dir).parse(text, name)


def load(path: str, process: Process | None = None) -> Netlist:
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    return parse(text, os.path.splitext(os.path.basename(path))[0], process, os.path.dirname(os.path.abspath(path)))


def patch(text: str, remove=(), replace=None, add=(), params=None) -> str:
    """文本级修改：按名字删元件、整行替换、追加新行、改 .param 的值。返回新文本。"""
    lines = normalize(text).split("\n")
    remove = {r.lower() for r in remove}
    replace = {k.lower(): v for k, v in (replace or {}).items()}
    params = params or {}
    out = []
    for ln in lines:
        st = ln.strip()
        if not st or st[0] in "*#." and not st.lower().startswith(".param"):
            out.append(ln)
            continue
        toks = _split(st)
        if not toks:
            out.append(ln)
            continue
        key = toks[0].lower()
        m = re.match(r"^\s*\.param\s+(.*)$", ln, re.I)
        if m:
            new = []
            for x in m.group(1).split():
                mm = re.match(r"^([A-Za-z_]\w*)=(.+)$", x)
                new.append(f"{mm.group(1)}={num(params[mm.group(1)], 6)}" if mm and mm.group(1) in params else x)
            out.append(".param " + " ".join(new))
            continue
        if key in remove:
            continue
        if key in replace:
            out.append(replace[key])
            continue
        out.append(ln)
    out += list(add)
    return "\n".join(out) + "\n"
