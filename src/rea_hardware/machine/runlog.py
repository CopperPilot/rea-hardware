"""One run-log format for simulation and hardware runs, so metrics computed from a log compare sim and real directly.

A :class:`RunLog` is a time vector plus named channels (each ``(T,)`` or ``(T, k)`` with column labels and a
unit), run metadata (scenario id, source = sim | hardware, machine, variant, trial, seed, controller) and a list of
discrete events (``{"t": s, "kind": "fall", ...}``). A :class:`LogSchema` names the channels a machine must log;
:meth:`RunLog.validate` checks a log against it. Saved as one ``.npz`` (arrays + a JSON header), numpy only.

Metric functions take a RunLog and nothing else (no simulator state), so the same function scores a hardware log.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .metrics import to_jsonable


@dataclass
class ChannelSpec:
    name: str
    unit: str
    columns: list[str] | None = None  # None: scalar channel (T,)
    required: bool = True
    doc: str = ""


@dataclass
class LogSchema:
    name: str
    version: int
    channels: list[ChannelSpec]

    def spec(self, name: str) -> ChannelSpec | None:
        return next((c for c in self.channels if c.name == name), None)

    def as_dict(self) -> dict:
        return {"name": self.name, "version": self.version,
                "channels": [{"name": c.name, "unit": c.unit, "columns": c.columns, "required": c.required,
                              "doc": c.doc} for c in self.channels]}


@dataclass
class RunLog:
    t: np.ndarray
    channels: dict[str, np.ndarray] = field(default_factory=dict)
    units: dict[str, str] = field(default_factory=dict)
    columns: dict[str, list[str]] = field(default_factory=dict)
    meta: dict = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)

    def __getitem__(self, name: str) -> np.ndarray:
        return self.channels[name]

    def __contains__(self, name: str) -> bool:
        return name in self.channels

    def column(self, name: str, col: str) -> np.ndarray:
        return self.channels[name][:, self.columns[name].index(col)]

    @property
    def dt(self) -> float:
        return float(np.median(np.diff(self.t))) if len(self.t) > 1 else 0.0

    def window(self, t0: float | None = None, t1: float | None = None) -> RunLog:
        """The part of the log with t0 <= t <= t1 (events filtered the same way)."""
        m = np.ones(len(self.t), bool)
        if t0 is not None:
            m &= self.t >= t0
        if t1 is not None:
            m &= self.t <= t1
        ev = [e for e in self.events if (t0 is None or e["t"] >= t0) and (t1 is None or e["t"] <= t1)]
        return RunLog(self.t[m], {k: v[m] for k, v in self.channels.items()}, dict(self.units),
                      dict(self.columns), dict(self.meta), ev)

    def validate(self, schema: LogSchema) -> list[str]:
        """Problems (missing required channel, wrong length, wrong column count or labels); empty when valid."""
        out = []
        n = len(self.t)
        for c in schema.channels:
            if c.name not in self.channels:
                if c.required:
                    out.append(f"missing channel {c.name}")
                continue
            a = self.channels[c.name]
            if a.shape[0] != n:
                out.append(f"{c.name}: {a.shape[0]} samples, time has {n}")
            if c.columns is None and a.ndim != 1:
                out.append(f"{c.name}: expected (T,), got {a.shape}")
            if c.columns is not None:
                if a.ndim != 2 or a.shape[1] != len(c.columns):
                    out.append(f"{c.name}: expected (T, {len(c.columns)}), got {a.shape}")
                elif self.columns.get(c.name) not in (None, c.columns):
                    out.append(f"{c.name}: column labels differ from the schema")
        return out

    def save(self, path: Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        header = {"units": self.units, "columns": self.columns, "meta": self.meta, "events": self.events}
        arrays = {f"ch__{k}": v for k, v in self.channels.items()}
        np.savez_compressed(path, t=self.t, header=np.array(json.dumps(header, default=to_jsonable)), **arrays)
        return path

    @classmethod
    def load(cls, path: Path) -> RunLog:
        with np.load(Path(path), allow_pickle=False) as z:
            header = json.loads(str(z["header"]))
            ch = {k[4:]: z[k] for k in z.files if k.startswith("ch__")}
            return cls(z["t"], ch, header["units"], header["columns"], header["meta"], header["events"])


class LogRecorder:
    """Append one sample per call (dict of channel -> scalar or 1-D array), then :meth:`to_log`."""

    def __init__(self, schema: LogSchema | None = None, meta: dict | None = None):
        self.schema = schema
        self.meta = dict(meta or {})
        self.t: list[float] = []
        self.rows: dict[str, list] = {}
        self.events: list[dict] = []

    def add(self, t: float, sample: dict):
        self.t.append(float(t))
        for k, v in sample.items():
            self.rows.setdefault(k, []).append(np.array(v, float, copy=True))

    def event(self, t: float, kind: str, **data):
        self.events.append({"t": float(t), "kind": kind, **data})

    def to_log(self) -> RunLog:
        ch = {k: np.array(v) for k, v in self.rows.items()}
        units, cols = {}, {}
        if self.schema is not None:
            self.meta.setdefault("schema", {"name": self.schema.name, "version": self.schema.version})
            for c in self.schema.channels:
                units[c.name] = c.unit
                if c.columns is not None:
                    cols[c.name] = list(c.columns)
        return RunLog(np.array(self.t), ch, units, cols, self.meta, list(self.events))
