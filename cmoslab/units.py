"""SI 后缀解析与工程记法格式化。

习惯与 SPICE / Spectre 一致：``m`` = 毫，``meg`` = 兆，``u`` = 微，单位字母可跟在后缀后
（``10pF``、``5uA``、``1kOhm``）并被忽略。
"""
from __future__ import annotations

import math
import re

import numpy as np

_SCALE = {"t": 1e12, "g": 1e9, "k": 1e3, "m": 1e-3, "u": 1e-6, "µ": 1e-6, "μ": 1e-6,
          "n": 1e-9, "p": 1e-12, "f": 1e-15, "a": 1e-18}
_PREFIXES = [(1e12, "T"), (1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"),
             (1e-6, "µ"), (1e-9, "n"), (1e-12, "p"), (1e-15, "f"), (1e-18, "a")]

_PLAIN = re.compile(r"^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$")
# 表达式里的“数字+后缀”：20u、180n、2.8G、1meg。前面不能紧贴标识符或小数点。
_IN_EXPR = re.compile(r"(?<![\w.])(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?([a-zA-Zµμ][a-zA-Zµμ]*)?")


def _suffix_scale(suf: str) -> float:
    low = suf.lower()
    if low.startswith("meg"):
        return 1e6
    if low.startswith("mil"):
        return 25.4e-6
    c = low[0]
    if c not in _SCALE:
        raise ValueError(f"未知的单位后缀 “{suf}”")
    return _SCALE[c]


def parse_value(tok: str | float | int) -> float:
    """``'20u'`` → ``2e-5``；``'10pF'`` → ``1e-11``；``'1meg'`` → ``1e6``。"""
    if isinstance(tok, (int, float)):
        return float(tok)
    s = tok.strip().strip("{}'\"")
    if _PLAIN.match(s):
        return float(s)
    m = re.match(r"^([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)([a-zA-Zµμ]+)$", s)
    if not m:
        raise ValueError(f"无法解析数值 “{tok}”")
    if "e" in m.group(1).lower():
        raise ValueError(f"指数形式不能再带后缀：“{tok}”")
    return float(m.group(1)) * _suffix_scale(m.group(2))


def try_value(tok: str) -> float | None:
    """是纯数值（含后缀）就返回数值，否则返回 None。"""
    try:
        return parse_value(tok)
    except ValueError:
        return None


def expand_scales(expr: str) -> str:
    """把表达式里的 ``20u`` 改写成 ``20e-6``，使其可被普通算术解析。"""
    def repl(m: re.Match) -> str:
        num, expo, suf = m.group(1), m.group(2), m.group(3)
        if expo:
            if suf:
                raise ValueError(f"指数形式不能再带后缀：“{m.group(0)}”")
            return num + expo
        if not suf:
            return num
        if suf[0].isdigit():
            return m.group(0)
        return f"({num}*{_suffix_scale(suf)!r})"
    return _IN_EXPR.sub(repl, expr)


def eng(v: float, unit: str = "", sig: int = 3) -> str:
    """工程记法：``eng(2e-5, 'A')`` → ``'20.0 µA'``。"""
    if v is None or (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
        return "—"
    if v == 0:
        return f"0 {unit}".strip()
    a = abs(v)
    for scale, pre in _PREFIXES:
        if a >= scale * (0.9995 if scale > 1e-18 else 0.0):
            x = v / scale
            dec = max(0, sig - 1 - int(math.floor(math.log10(abs(x)))))
            return f"{x:.{dec}f} {pre}{unit}".strip()
    return f"{v:g} {unit}".strip()


def num(v: float, sig: int = 4) -> str:
    """普通数字（给表格和 JSON 文本用）。"""
    if v is None or (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
        return "nan"
    if v == 0:
        return "0"
    dec = max(0, sig - 1 - int(math.floor(math.log10(abs(v)))))
    if abs(v) >= 1e4 or abs(v) < 1e-3:
        return f"{v:.{sig-1}e}"
    return f"{v:.{dec}f}"


def db(x):
    """20·log10(x)；x ≤ 0 或非数值记 nan。支持数组（波特图用）。"""
    if isinstance(x, np.ndarray) and x.ndim > 0:
        with np.errstate(divide="ignore", invalid="ignore"):
            return 20.0 * np.log10(np.where(x > 0, x, np.nan))
    return 20.0 * math.log10(x) if (x and x > 0 and math.isfinite(x)) else float("nan")


def undb(x: float) -> float:
    return 10.0 ** (x / 20.0)
