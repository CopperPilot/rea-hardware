"""Scorecard framework shared by the vehicle events and the robot test suite (Formula-Student style: pass/fail
inspection gates first, then scored events).

* :class:`ScoreRow`: one line of a scorecard (area, check, PASS / FAIL / MISSING / REPORTED / STUB, value, limit,
  source, stale). The vehicle's parity scorecard uses it as ``SimRow`` (vehicle/parity/scorecard.py).
* :class:`Criterion`: a named pass mark (``metric <op> limit``) evaluated against a metrics dict.
* :class:`TrialStats`: n, mean, worst case, variance (and min / max) of one metric over repeated trials.
* :class:`TestResult` / :class:`Scorecard`: one test (id, name, tier, status, metrics, criteria, trial statistics,
  notes) and the collection written as scorecard.json + a markdown summary.

Status words: PASS, FAIL, MISSING (a required result does not exist: fails), REPORTED (measured, no pass mark),
STUB (scenario defined but not runnable yet; ``needs`` says what is missing; does not fail the card but is listed).
"""

from __future__ import annotations

import json
import math
import operator
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from .metrics import to_jsonable

STATUSES = ("PASS", "FAIL", "MISSING", "REPORTED", "STUB")


@dataclass
class ScoreRow:
    area: str
    check: str
    status: str  # PASS / FAIL / MISSING / REPORTED (/ STUB)
    value: str = ""
    limit: str = ""
    source: str = ""
    stale: str = ""  # non-empty: why this result does not describe the rendered model

    def as_dict(self):
        return asdict(self)

    @property
    def ok(self) -> bool:
        return self.status in ("PASS", "REPORTED") and not self.stale


_OPS = {"<=": operator.le, "<": operator.lt, ">=": operator.ge, ">": operator.gt, "==": operator.eq}


@dataclass
class Criterion:
    """``metric <op> limit``; ``tag`` says where the limit comes from (C / P / I / O / Prop, as in the SPEC)."""

    metric: str
    op: str
    limit: float
    tag: str = "Prop"
    note: str = ""

    @classmethod
    def parse(cls, d: dict | str) -> Criterion:
        """From ``{"metric": m, "op": "<=", "limit": x, ...}`` or the short form ``"m <= x"``."""
        if isinstance(d, str):
            m, op, lim = d.split()
            return cls(m, op, float(lim))
        return cls(d["metric"], d["op"], float(d["limit"]), d.get("tag", "Prop"), d.get("note", ""))

    def evaluate(self, metrics: dict) -> dict:
        v = metrics.get(self.metric)
        ok = None if v is None or (isinstance(v, float) and math.isnan(v)) else bool(_OPS[self.op](v, self.limit))
        return {"metric": self.metric, "value": v, "op": self.op, "limit": self.limit, "tag": self.tag,
                "pass": ok, "note": self.note}


@dataclass
class TrialStats:
    """Statistics of one metric over repeated trials. ``worst`` is the max when larger is worse (``higher_is_worse``),
    else the min. Variance is the sample variance (ddof = 1; 0 for a single trial)."""

    n: int
    mean: float
    worst: float
    variance: float
    min: float
    max: float

    @classmethod
    def of(cls, values, higher_is_worse: bool = False) -> TrialStats:
        v = np.asarray([x for x in values if x is not None], float)
        if v.size == 0:
            return cls(0, float("nan"), float("nan"), float("nan"), float("nan"), float("nan"))
        var = float(v.var(ddof=1)) if v.size > 1 else 0.0
        return cls(int(v.size), float(v.mean()), float(v.max() if higher_is_worse else v.min()), var,
                   float(v.min()), float(v.max()))

    def as_dict(self):
        return asdict(self)


@dataclass
class TestResult:
    __test__ = False  # not a pytest test class

    id: str
    name: str
    tier: int
    status: str
    metrics: dict = field(default_factory=dict)
    criteria: list = field(default_factory=list)  # Criterion.evaluate() dicts
    trials: dict = field(default_factory=dict)  # metric -> TrialStats.as_dict()
    trial_count: int = 1
    needs: list = field(default_factory=list)  # for STUB: what is missing (controller, hardware, ...)
    notes: list = field(default_factory=list)
    source: str = "sim"  # sim | hardware

    @staticmethod
    def status_from(criteria: list[dict]) -> str:
        """PASS if every criterion passes, FAIL if any fails or cannot be evaluated, REPORTED if there are none."""
        if not criteria:
            return "REPORTED"
        return "PASS" if all(c["pass"] is True for c in criteria) else "FAIL"

    def as_dict(self):
        return asdict(self)


@dataclass
class Scorecard:
    title: str
    meta: dict = field(default_factory=dict)
    results: list[TestResult] = field(default_factory=list)

    def add(self, r: TestResult) -> TestResult:
        self.results.append(r)
        return r

    @property
    def passed(self) -> bool:
        """Every runnable test passed (STUB and REPORTED do not fail the card; MISSING does)."""
        return all(r.status in ("PASS", "REPORTED", "STUB") for r in self.results)

    def counts(self) -> dict:
        c = {s: 0 for s in STATUSES}
        for r in self.results:
            c[r.status] = c.get(r.status, 0) + 1
        return c

    def as_dict(self):
        return {"title": self.title, "pass": self.passed, "counts": self.counts(), "meta": self.meta,
                "results": [r.as_dict() for r in self.results]}

    def write_json(self, path: Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.as_dict(), indent=2, default=to_jsonable))
        return path

    def markdown_table(self) -> str:
        lines = ["| Test | Status | Trials | Key results |", "|---|---|---|---|"]
        for r in self.results:
            key = "; ".join(f"{c['metric']} {_fmt(c['value'])} {c['op']} {_fmt(c['limit'])}" for c in r.criteria)
            if r.status == "STUB":
                key = "needs " + ", ".join(r.needs)
            lines.append(f"| {r.id} {r.name} | {r.status} | {r.trial_count} | {key} |")
        return "\n".join(lines)


def _fmt(x, n=3):
    if isinstance(x, bool) or x is None:
        return str(x)
    if isinstance(x, (int, float, np.floating, np.integer)):
        return f"{float(x):.{n}g}"
    return str(x)
