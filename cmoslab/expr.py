"""网表参数表达式：只允许算术、比较和少量函数，不执行任意代码。

``20u``、``180n``、``1meg`` 这类带后缀的数会先被改写成科学计数法，再按 AST 求值。
"""
from __future__ import annotations

import ast
import math
from typing import Iterable

from .units import expand_scales

_FUNCS = {
    "sqrt": math.sqrt, "exp": math.exp, "log": math.log, "log10": math.log10,
    "abs": abs, "min": min, "max": max, "pow": pow, "tanh": math.tanh,
    "atan": math.atan, "floor": math.floor, "ceil": math.ceil, "round": round,
}
_CONSTS = {"pi": math.pi, "e": math.e, "kB": 1.380649e-23, "q": 1.602176634e-19}
_CMP = {ast.Lt: lambda a, b: a < b, ast.LtE: lambda a, b: a <= b, ast.Gt: lambda a, b: a > b,
        ast.GtE: lambda a, b: a >= b, ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b}


class ExprError(ValueError):
    """表达式语法错误或引用了未知参数。"""


def _prep(expr: str) -> str:
    s = expr.strip()
    if s.startswith("{") and s.endswith("}"):
        s = s[1:-1]
    if s.startswith(("'", '"')) and s.endswith(("'", '"')) and len(s) >= 2:
        s = s[1:-1]
    s = expand_scales(s).replace("^", "**")
    return s


def parse(expr: str) -> ast.AST:
    try:
        return ast.parse(_prep(expr), mode="eval")
    except SyntaxError as exc:
        raise ExprError(f"表达式语法错误：{expr!r}") from exc


def _ev(node: ast.AST, ns: dict, expr: str):
    if isinstance(node, ast.Expression):
        return _ev(node.body, ns, expr)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id in ns:
            return float(ns[node.id])
        if node.id in _CONSTS:
            return _CONSTS[node.id]
        raise ExprError(f"未知参数 {node.id!r}（表达式 {expr!r}）")
    if isinstance(node, ast.BinOp):
        a = _ev(node.left, ns, expr)
        b = _ev(node.right, ns, expr)
        op = type(node.op)
        if op is ast.Add:
            return a + b
        if op is ast.Sub:
            return a - b
        if op is ast.Mult:
            return a * b
        if op is ast.Div:
            return a / b
        if op is ast.Pow:
            return a ** b
        if op is ast.Mod:
            return math.fmod(a, b)
    if isinstance(node, ast.UnaryOp):
        v = _ev(node.operand, ns, expr)
        return (+v if isinstance(node.op, ast.UAdd) else -v)
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCS or node.keywords:
            raise ExprError(f"不允许的函数调用（表达式 {expr!r}）")
        return float(_FUNCS[node.func.id](*[_ev(a, ns, expr) for a in node.args]))
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        return float(_CMP[type(node.ops[0])](_ev(node.left, ns, expr), _ev(node.comparators[0], ns, expr)))
    if isinstance(node, ast.BoolOp):
        vals = [_ev(v, ns, expr) for v in node.values]
        return float(all(vals) if isinstance(node.op, ast.And) else any(vals))
    if isinstance(node, ast.IfExp):
        return _ev(node.body if _ev(node.test, ns, expr) else node.orelse, ns, expr)
    raise ExprError(f"表达式里有不支持的写法（{expr!r}）")


def evaluate(expr: str | float | int, ns: dict) -> float:
    """在命名空间 ``ns`` 里求值，返回 float。"""
    if isinstance(expr, (int, float)):
        return float(expr)
    return _ev(parse(str(expr)), ns, expr)


def names(expr: str) -> set[str]:
    """表达式引用的参数名（不含函数与常数）。"""
    out = set()
    for node in ast.walk(parse(expr)):
        if isinstance(node, ast.Name):
            out.add(node.id)
    return out - set(_FUNCS) - set(_CONSTS)


class _Sub(ast.NodeTransformer):
    def __init__(self, mapping: dict[str, str]):
        self.mapping = mapping
        self.hit = False

    def visit_Name(self, node: ast.Name) -> ast.AST:
        if node.id in self.mapping:
            self.hit = True
            return ast.copy_location(parse(self.mapping[node.id]).body, node)
        return node


def substitute(expr: str, mapping: dict[str, str]) -> str:
    """把 ``mapping`` 里的名字替换成对应的表达式字符串，返回新的表达式字符串。"""
    tree = parse(expr)
    new = _Sub(mapping).visit(tree)
    ast.fix_missing_locations(new)
    return ast.unparse(new)


def resolve_scope(scope: dict[str, str]) -> dict[str, str]:
    """把作用域内互相引用的表达式展开到不再引用作用域内的名字（循环引用报错）。"""
    out = dict(scope)
    for _ in range(len(scope) + 1):
        changed = False
        for k, v in out.items():
            mapping = {n: x for n, x in out.items() if n != k}
            nv = substitute(v, mapping)
            if nv != v:
                out[k] = nv
                changed = True
        if not changed:
            break
    for k, v in out.items():
        left = names(v) & set(out)
        if left:
            raise ExprError(f"参数 {k!r} 循环引用：{sorted(left)}")
    return out


def depends_on(expr: str, vars: Iterable[str]) -> bool:
    return bool(names(expr) & set(vars))
