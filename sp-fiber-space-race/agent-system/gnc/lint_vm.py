"""Static checker for the onboard Python-subset VM (FLIGHT_VM_SPEC §1).

    uv run python -m gnc.lint_vm gnc/flight_sw/ascent_v1.py step
Prints OK or a list of violations; exit code 1 on violations.
"""
from __future__ import annotations

import ast
import sys

MAX_SOURCE = 24_576
ALLOWED_CALLS = {
    "abs", "fabs", "sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "hypot", "exp", "log",
    "log10", "pow", "floor", "ceil", "round", "radians", "degrees", "clamp", "min", "max", "sum", "len",
    "int", "float", "bool", "isnan", "isinf", "range",
}
ALLOWED_METHODS = {"get", "append", "keys", "values", "items", "pop"}
BANNED = {
    ast.Lambda: "lambda", ast.ClassDef: "class", ast.Try: "try", ast.With: "with", ast.Global: "global",
    ast.Nonlocal: "nonlocal", ast.Delete: "del", ast.Assert: "assert", ast.Yield: "yield",
    ast.YieldFrom: "yield from", ast.AsyncFunctionDef: "async", ast.Await: "await",
    ast.ListComp: "list comprehension", ast.DictComp: "dict comprehension", ast.SetComp: "set comprehension",
    ast.GeneratorExp: "generator expression", ast.Set: "set literal", ast.Starred: "star-args",
    ast.JoinedStr: "f-string", ast.ImportFrom: "from-import", ast.Raise: "raise",
}
if hasattr(ast, "TryStar"):
    BANNED[ast.TryStar] = "try"


def lint(src: str, entry: str = "step") -> list[str]:
    errs: list[str] = []
    if len(src.encode()) > MAX_SOURCE:
        errs.append(f"source {len(src.encode())} bytes > {MAX_SOURCE}")
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        return [f"line {e.lineno}: syntax error {e.msg}"]
    defs = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    if entry not in defs:
        errs.append(f"missing def {entry}(telem, mem)")
    for node in ast.walk(tree):
        ln = getattr(node, "lineno", "?")
        for t, name in BANNED.items():
            if isinstance(node, t):
                errs.append(f"line {ln}: '{name}' not supported")
        if isinstance(node, ast.Compare) and any(isinstance(o, (ast.Is, ast.IsNot)) for o in node.ops):
            errs.append(f"line {ln}: use == None / != None instead of is / is not")
        if isinstance(node, ast.AugAssign) and isinstance(node.op, (ast.FloorDiv, ast.Mod, ast.Pow)):
            errs.append(f"line {ln}: augmented //=, %=, **= not supported")
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name != "math":
                    errs.append(f"line {ln}: import {a.name} not allowed (only math)")
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id not in ALLOWED_CALLS and f.id not in defs:
                errs.append(f"line {ln}: call to unsupported builtin '{f.id}'")
            if isinstance(f, ast.Attribute):
                if isinstance(f.value, ast.Name) and f.value.id == "math":
                    if f.attr not in ALLOWED_CALLS:
                        errs.append(f"line {ln}: math.{f.attr} not supported")
                elif f.attr not in ALLOWED_METHODS:
                    errs.append(f"line {ln}: method .{f.attr}() may not be supported")
            if node.keywords:
                errs.append(f"line {ln}: keyword arguments may not be supported")
        if isinstance(node, ast.FunctionDef) and (node.args.vararg or node.args.kwarg or node.decorator_list):
            errs.append(f"line {ln}: *args/**kwargs/decorators not supported")
    return errs


def vm_globals() -> dict:
    """Builtins the VM exposes, for running controllers in the local twin."""
    import math as m
    g = {k: getattr(m, k) for k in ("sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "atan2", "hypot",
                                     "exp", "log", "log10", "pow", "floor", "ceil", "radians", "degrees",
                                     "fabs", "isnan", "isinf")}
    g.update(abs=abs, round=round, min=min, max=max, sum=sum, len=len, int=int, float=float, bool=bool,
             range=range, clamp=lambda x, lo, hi: max(lo, min(hi, x)), math=m)
    return {"__builtins__": {"__import__": __import__}, **g}


def load_controller(path: str, entry: str = "step"):
    src = open(path).read()
    errs = lint(src, entry)
    if errs:
        raise ValueError("VM lint failed:\n" + "\n".join(errs))
    g = vm_globals()
    exec(compile(src, path, "exec"), g)
    return g[entry], src


if __name__ == "__main__":
    path, entry = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "step")
    errs = lint(open(path).read(), entry)
    print("OK" if not errs else "\n".join(errs))
    sys.exit(1 if errs else 0)
