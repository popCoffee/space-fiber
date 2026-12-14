"""Small forecasting toolkit for agents: pure Python, deterministic, no file or network access.

Every model is scored by walk-forward backtest against two baselines ("no change" and "back to the recent average"), so an agent can tell a
real signal from a line through noise. Series are short (tens to hundreds of samples), so the models are too.
"""
from __future__ import annotations

import math
from statistics import median


def solve(a: list[list[float]], b: list[float]) -> list[float] | None:
    """Gaussian elimination with partial pivoting. None if singular."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        if abs(m[p][c]) < 1e-12:
            return None
        m[c], m[p] = m[p], m[c]
        for r in range(c + 1, n):
            f = m[r][c] / m[c][c]
            for k in range(c, n + 1):
                m[r][k] -= f * m[c][k]
    x = [0.0] * n
    for r in range(n - 1, -1, -1):
        x[r] = (m[r][n] - sum(m[r][k] * x[k] for k in range(r + 1, n))) / m[r][r]
    return x


def ols(xs: list[list[float]], ys: list[float], ridge: float = 1e-9) -> list[float] | None:
    """Least squares with intercept (first coefficient)."""
    rows = [[1.0] + list(x) for x in xs]
    k = len(rows[0])
    xtx = [[sum(r[i] * r[j] for r in rows) + (ridge if i == j else 0.0) for j in range(k)] for i in range(k)]
    return solve(xtx, [sum(r[i] * y for r, y in zip(rows, ys)) for i in range(k)])


# ---- one-series models: each takes history and returns `steps` future values

def naive(y, steps):
    return [y[-1]] * steps


def mean(y, steps, window: int = 24):
    w = y[-window:]
    return [sum(w) / len(w)] * steps


def drift(y, steps):
    slope = (y[-1] - y[0]) / max(len(y) - 1, 1)
    return [y[-1] + slope * (i + 1) for i in range(steps)]


def linear(y, steps, window: int = 24):
    w = y[-window:]
    c = ols([[float(i)] for i in range(len(w))], w)
    if not c:
        return naive(y, steps)
    return [c[0] + c[1] * (len(w) + i) for i in range(steps)]


def holt(y, steps, damp: float = 0.9):
    """Damped double exponential smoothing; alpha and beta picked by one-step error on the history."""
    def run(alpha, beta):
        level, trend, sse = y[0], y[1] - y[0], 0.0
        for v in y[1:]:
            pred = level + damp * trend
            sse += (v - pred) ** 2
            new = alpha * v + (1 - alpha) * pred
            trend = beta * (new - level) + (1 - beta) * damp * trend
            level = new
        return sse, level, trend
    if len(y) < 3:
        return naive(y, steps)
    _, level, trend = min((run(a, b) for a in (0.2, 0.4, 0.6, 0.8) for b in (0.1, 0.3, 0.5)), key=lambda r: r[0])
    out, acc = [], 0.0
    for i in range(steps):
        acc += damp ** (i + 1)
        out.append(level + acc * trend)
    return out


def ar(y, steps, p: int = 3):
    """AR(p) on first differences."""
    d = [b - a for a, b in zip(y, y[1:])]
    if len(d) < p + 4:
        return naive(y, steps)
    c = ols([d[i:i + p] for i in range(len(d) - p)], d[p:], ridge=1e-6)
    if not c:
        return naive(y, steps)
    hist, last, out = d[-p:], y[-1], []
    for _ in range(steps):
        nxt = c[0] + sum(ci * hi for ci, hi in zip(c[1:], hist))
        last += nxt
        out.append(last)
        hist = hist[1:] + [nxt]
    return out


MODELS = {"naive": naive, "mean": mean, "drift": drift, "linear": linear, "holt": holt, "ar": ar}


BASELINES = ("naive", "mean")


def backtest(y: list[float], steps: int, folds: int = 20) -> dict[str, float]:
    """Mean absolute error of each model at `steps` ahead, over the last `folds` forecast origins."""
    errs = {m: [] for m in MODELS}
    first = max(6, len(y) - steps - folds + 1)
    for origin in range(first, len(y) - steps + 1):
        for name, fn in MODELS.items():
            pred = fn(y[:origin], steps)[-1]
            if math.isfinite(pred):
                errs[name].append(abs(pred - y[origin + steps - 1]))
    return {m: sum(e) / len(e) for m, e in errs.items() if e}


def forecast(points: list[tuple[float, float]], horizon_ticks: int) -> dict:
    """points = [(tick, value), ...]. Picks the model with the lowest backtest error and projects it."""
    pts = sorted((float(t), float(v)) for t, v in points if t is not None and v is not None and math.isfinite(float(v)))
    if len(pts) < 8:
        return {"error": f"need at least 8 points, got {len(pts)}"}
    ticks, y = [p[0] for p in pts], [p[1] for p in pts]
    step = median(b - a for a, b in zip(ticks, ticks[1:])) or 1.0
    steps = max(1, min(round(horizon_ticks / step), max(1, len(y) // 3)))
    scores = backtest(y, steps)
    if not scores:
        return {"error": "series too short to backtest at that horizon; ask for a shorter horizon"}
    best = min(scores, key=scores.get)
    path = MODELS[best](y, steps)
    base = min(scores.get(b, math.inf) for b in BASELINES)     # the better of "no change" and "back to average"
    skill = 1 - scores[best] / base if 0 < base < math.inf else 0.0
    scale = (sum(abs(v) for v in y) / len(y)) or 1.0
    return {
        "n_points": len(y), "tick_step": step, "last_tick": ticks[-1], "last_value": round(y[-1], 4),
        "horizon_ticks": steps * step, "model": best, "forecast": round(path[-1], 4),
        "path": [round(v, 4) for v in path[:: max(1, steps // 6)]],
        "backtest_mae": {m: round(e, 4) for m, e in sorted(scores.items(), key=lambda kv: kv[1])},
        "mae_pct_of_level": round(100 * scores[best] / scale, 2),
        "skill_vs_baseline": round(skill, 3),
        "verdict": ("no trend signal: no better than assuming no change or a return to average; do not act on a direction"
                    if skill < 0.15 else "modest edge over the baselines" if skill < 0.35 else "clear edge over the baselines"),
    }


def regress(columns: list[str], rows: list[list], target: str) -> dict:
    """Linear regression of `target` on the other numeric columns, scored on a held-out last 25% (time order)."""
    if target not in columns:
        return {"error": f"target {target!r} not in columns {columns}"}
    ti = columns.index(target)
    feats = [i for i in range(len(columns)) if i != ti]
    data = [[float(r[i]) for i in feats] + [float(r[ti])] for r in rows
            if all(isinstance(r[i], (int, float)) and math.isfinite(float(r[i])) for i in feats + [ti])]
    if len(data) < 4 * (len(feats) + 2):
        return {"error": f"need at least {4 * (len(feats) + 2)} complete numeric rows, got {len(data)}"}
    cut = int(len(data) * 0.75)
    train, test = data[:cut], data[cut:]
    mu = [sum(r[j] for r in train) / len(train) for j in range(len(feats))]
    sd = [math.sqrt(sum((r[j] - mu[j]) ** 2 for r in train) / len(train)) or 1.0 for j in range(len(feats))]
    z = lambda r: [(r[j] - mu[j]) / sd[j] for j in range(len(feats))]          # noqa: E731
    c = ols([z(r) for r in train], [r[-1] for r in train], ridge=1e-6)
    if not c:
        return {"error": "features are collinear"}
    pred = lambda r: c[0] + sum(ci * xi for ci, xi in zip(c[1:], z(r)))      # noqa: E731

    def r2(part):
        ys = [r[-1] for r in part]
        m = sum(ys) / len(ys)
        tot = sum((v - m) ** 2 for v in ys)
        return round(1 - sum((r[-1] - pred(r)) ** 2 for r in part) / tot, 3) if tot > 0 else None
    return {"n_train": len(train), "n_test": len(test), "r2_train": r2(train), "r2_test": r2(test),
            "standardized_coefficients": {columns[i]: round(c[k + 1], 4) for k, i in enumerate(feats)},
            "note": "r2_test is out of sample (the most recent 25% of rows). Below ~0.3, treat the relationship as unproven."}
