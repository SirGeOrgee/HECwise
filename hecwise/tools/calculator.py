"""Deterministic calculator for financial and quantitative analysis.

"Agents for judgment, deterministic code for deterministic operations": the model
writes the formula and names its inputs; this module computes the result exactly.
Only a whitelisted arithmetic subset of Python expressions is evaluated (AST walk,
no eval/exec), so the tool cannot run arbitrary code.
"""
from __future__ import annotations

import ast
import math
import operator

MAX_ABS = 1e18


class CalcError(ValueError):
    pass


def npv(rate, cashflows):
    """NPV with cashflows[0] at t=0."""
    return sum(cf / (1 + rate) ** t for t, cf in enumerate(cashflows))


def irr(cashflows, lo=-0.99, hi=10.0, tol=1e-10, max_iter=500):
    f = lambda r: npv(r, cashflows)  # noqa: E731
    flo, fhi = f(lo), f(hi)
    if flo * fhi > 0:
        raise CalcError("IRR not bracketed: cash flows may not change sign")
    for _ in range(max_iter):
        mid = (lo + hi) / 2
        fm = f(mid)
        if abs(fm) < tol:
            return mid
        if flo * fm < 0:
            hi, fhi = mid, fm
        else:
            lo, flo = mid, fm
    return (lo + hi) / 2


def pmt(rate, nper, pv, fv=0.0):
    if rate == 0:
        return -(pv + fv) / nper
    return -(rate * (pv * (1 + rate) ** nper + fv)) / ((1 + rate) ** nper - 1)


def fv(rate, nper, pmt_=0.0, pv=0.0):
    if rate == 0:
        return -(pv + pmt_ * nper)
    return -(pv * (1 + rate) ** nper + pmt_ * ((1 + rate) ** nper - 1) / rate)


def pv(rate, nper, pmt_=0.0, fv_=0.0):
    if rate == 0:
        return -(fv_ + pmt_ * nper)
    return -(fv_ + pmt_ * ((1 + rate) ** nper - 1) / rate) / (1 + rate) ** nper


def cagr(start, end, years):
    if start <= 0 or years <= 0:
        raise CalcError("CAGR needs start > 0 and years > 0")
    return (end / start) ** (1 / years) - 1


def pct_change(old, new):
    if old == 0:
        raise CalcError("percentage change from zero is undefined")
    return (new - old) / old


def compound(value, rate, periods):
    return value * (1 + rate) ** periods


def roi(gain, cost):
    if cost == 0:
        raise CalcError("ROI with zero cost is undefined")
    return (gain - cost) / cost


def payback(investment, cashflows):
    """Periods until cumulative cashflows recover the (positive) investment; fractional."""
    cum = 0.0
    for i, cf in enumerate(cashflows, start=1):
        if cum + cf >= investment:
            return i - 1 + (investment - cum) / cf if cf else float(i)
        cum += cf
    raise CalcError("investment not recovered within the cash flows given")


FUNCTIONS = {
    "abs": abs, "round": round, "min": min, "max": max, "sum": sum, "len": len,
    "sqrt": math.sqrt, "log": math.log, "log10": math.log10, "exp": math.exp,
    "floor": math.floor, "ceil": math.ceil,
    "npv": npv, "irr": irr, "pmt": pmt, "fv": fv, "pv": pv, "cagr": cagr,
    "pct_change": pct_change, "compound": compound, "roi": roi, "payback": payback,
    "mean": lambda xs: sum(xs) / len(xs),
}
BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
          ast.Pow: operator.pow, ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv}
UNOPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _eval(node, names):
    if isinstance(node, ast.Expression):
        return _eval(node.body, names)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in names:
            return names[node.id]
        raise CalcError(f"unknown variable '{node.id}'")
    if isinstance(node, ast.BinOp) and type(node.op) in BINOPS:
        left, right = _eval(node.left, names), _eval(node.right, names)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise CalcError("exponent too large")
        try:
            val = BINOPS[type(node.op)](left, right)
        except ZeroDivisionError as exc:
            raise CalcError("division by zero") from exc
        if isinstance(val, (int, float)) and abs(val) > MAX_ABS:
            raise CalcError("result out of range")
        return val
    if isinstance(node, ast.UnaryOp) and type(node.op) in UNOPS:
        return UNOPS[type(node.op)](_eval(node.operand, names))
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_eval(e, names) for e in node.elts]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS:
        if node.keywords:
            raise CalcError("keyword arguments are not supported")
        args = [_eval(a, names) for a in node.args]
        try:
            return FUNCTIONS[node.func.id](*args)
        except CalcError:
            raise
        except Exception as exc:
            raise CalcError(f"{node.func.id}(): {exc}") from exc
    raise CalcError(f"unsupported expression element: {type(node).__name__}")


def calculate(expression: str, variables: dict | None = None) -> float | list:
    if not expression or len(expression) > 500:
        raise CalcError("expression missing or too long")
    names = {}
    for k, v in (variables or {}).items():
        if not str(k).isidentifier():
            raise CalcError(f"invalid variable name '{k}'")
        if isinstance(v, dict):
            v = v.get("value")
        if isinstance(v, bool) or not isinstance(v, (int, float, list)):
            raise CalcError(f"variable '{k}' must be a number or list of numbers")
        names[k] = v
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise CalcError(f"syntax error: {exc.msg}") from exc
    return _eval(tree, names)


def format_number(x) -> str:
    if isinstance(x, list):
        return "[" + ", ".join(format_number(v) for v in x) + "]"
    if isinstance(x, float):
        if x.is_integer() and abs(x) < 1e15:
            return f"{int(x):,}"
        return f"{x:,.6g}" if abs(x) < 1e-3 or abs(x) >= 1e6 else f"{x:,.4f}".rstrip("0").rstrip(".")
    return f"{x:,}"
