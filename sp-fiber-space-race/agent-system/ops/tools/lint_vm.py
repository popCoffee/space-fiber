"""Checks a flight script against the onboard VM grammar (spacerace-docs/docs_flight-vm section 1)."""
import ast, math, re, sys
BUILTINS = {n: getattr(math, n) for n in "fabs sqrt sin cos tan asin acos atan atan2 hypot exp log log10 pow floor ceil radians degrees isnan isinf".split()}
BUILTINS |= dict(abs=abs, round=round, min=min, max=max, sum=sum, len=len, int=int, float=float, bool=bool, range=range,
                 clamp=lambda x, lo, hi: max(lo, min(hi, x)))
BAD = (ast.Lambda, ast.ClassDef, ast.Try, ast.With, ast.Global, ast.Nonlocal, ast.Delete, ast.Assert, ast.Yield, ast.YieldFrom,
       ast.Is, ast.IsNot, ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp, ast.JoinedStr, ast.ImportFrom, ast.NamedExpr,
       ast.AsyncFunctionDef, ast.Await, ast.Starred, ast.Set, ast.Raise, ast.Match)

def lint(src, entry="step"):
    errs = []
    if len(src.encode()) > 24576: errs.append("source over 24576 bytes")
    tree = ast.parse(src)
    funcs = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    if entry not in funcs: errs.append(f"missing def {entry}")
    for n in ast.walk(tree):
        line = getattr(n, "lineno", "?")
        if isinstance(n, BAD): errs.append(f"line {line}: {type(n).__name__} not supported")
        if isinstance(n, ast.Import) and any(a.name != "math" for a in n.names): errs.append(f"line {line}: only math can be imported")
        if isinstance(n, ast.AugAssign) and isinstance(n.op, (ast.FloorDiv, ast.Mod, ast.Pow)): errs.append(f"line {line}: augmented operator not supported")
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id not in BUILTINS and n.func.id not in funcs:
            errs.append(f"line {line}: unknown function {n.func.id}")
    return errs

def load(path, entry="step", **consts):
    """Compile a script with only VM builtins visible. Keyword arguments replace its NAME = number constants."""
    src = open(path).read()
    for k, v in consts.items():
        src, n = re.subn(rf"(?m)^(\s+{k} = ).*$", rf"\g<1>{v!r}", src, count=1)
        if not n: raise SystemExit(f"no constant {k}")
    errs = lint(src, entry)
    if errs: raise SystemExit("\n".join(errs))
    env = {"__builtins__": {"__import__": __import__}, "math": math, **BUILTINS}
    exec(compile(src, path, "exec"), env)
    return env[entry]

if __name__ == "__main__":
    e = lint(open(sys.argv[1]).read(), sys.argv[2] if len(sys.argv) > 2 else "step")
    print("\n".join(e) or "OK"); sys.exit(bool(e))
