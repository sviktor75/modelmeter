"""Tiny stats helpers (median, stdev, percentiles) — no numpy dependency."""
from __future__ import annotations

import math


def median(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    n = len(s)
    mid = n // 2
    return s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2.0


def stdev(values: list[float]) -> float | None:
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    var = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    return math.sqrt(var)


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile, p in [0, 100]."""
    if not values:
        return None
    s = sorted(values)
    k = max(0, min(len(s) - 1, math.ceil(p / 100.0 * len(s)) - 1))
    return s[k]


def summarize(values: list[float]) -> dict:
    return {
        "median": median(values),
        "stdev": stdev(values),
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "values": values,
    }
