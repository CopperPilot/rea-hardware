"""Metric helpers shared by vehicle events and robot scenarios: JSON writing of numpy results and simple
time-series measures. Moved here from vehicle/events/common.py, which re-exports them."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np


def to_jsonable(o):
    """``json.dumps(default=...)`` hook for numpy scalars and arrays."""
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (np.bool_,)):
        return bool(o)
    raise TypeError(type(o))


def write_metrics(path: Path, metrics: dict):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(metrics, indent=2, default=to_jsonable))
    return path


def first_time(t, cond):
    """First time at which ``cond`` holds, else None."""
    idx = np.flatnonzero(cond)
    return float(t[idx[0]]) if len(idx) else None


def longest_run(t, cond):
    """Longest contiguous duration where cond is true."""
    best, start = 0.0, None
    for i, c in enumerate(cond):
        if c and start is None:
            start = t[i]
        if (not c or i == len(cond) - 1) and start is not None:
            best = max(best, (t[i] if not c else t[i]) - start)
            start = None
    return best
