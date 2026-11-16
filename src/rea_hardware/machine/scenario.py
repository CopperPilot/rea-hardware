"""Test scenarios as YAML files that run the same way in simulation and on hardware.

A scenario says *what* is done to the machine and how it is judged, never how a particular backend does it:

    id: T0.4                     # test id (tier.number)
    name: Tilt
    tier: 0
    kind: tilt                   # the runner a backend dispatches on
    runs_on: [sim, hardware]
    status: ready | stub         # stub: defined, not runnable yet; ``needs`` lists what is missing
    needs: []                    # e.g. [controller, hardware]
    trials: 3                    # repeated trials -> TrialStats per metric
    spec: ["SPEC 10 Tilt"]       # what the test checks
    params: {...}                # backend-independent inputs (angles, forces, durations, tolerances)
    criteria:                    # pass marks evaluated on the metrics computed from the run log
      - {metric: min_tilt_deg, op: ">=", limit: 5.0, tag: Prop, note: "..."}
    metrics: [...]               # metric names the runner reports (documentation)

The machine package (robot/, later vehicle/) maps ``kind`` to a runner and supplies the log schema.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .scorecard import Criterion


@dataclass
class Scenario:
    id: str
    name: str
    tier: int
    kind: str
    description: str = ""
    runs_on: list[str] = field(default_factory=lambda: ["sim", "hardware"])
    status: str = "ready"  # ready | stub
    needs: list[str] = field(default_factory=list)
    trials: int = 1
    spec: list[str] = field(default_factory=list)
    params: dict = field(default_factory=dict)
    criteria: list[Criterion] = field(default_factory=list)
    metrics: list[str] = field(default_factory=list)
    path: str = ""

    @property
    def runnable(self) -> bool:
        return self.status == "ready"

    @classmethod
    def from_dict(cls, d: dict, path: str = "") -> Scenario:
        known = {k: d[k] for k in ("id", "name", "tier", "kind", "description", "runs_on", "status", "needs",
                                   "trials", "spec", "params", "metrics") if k in d}
        known["id"] = str(known["id"])
        s = cls(**known, path=path)
        s.criteria = [Criterion.parse(c) for c in d.get("criteria", [])]
        if s.status not in ("ready", "stub"):
            raise ValueError(f"{path}: status must be ready or stub, not {s.status!r}")
        return s


def load_scenario(path: Path) -> Scenario:
    path = Path(path)
    return Scenario.from_dict(yaml.safe_load(path.read_text()), str(path))


def _id_key(s: Scenario):
    return tuple(int(p) if p.isdigit() else p for p in s.id.lstrip("T").replace(".", " ").split())


def load_dir(folder: Path, tier: int | None = None) -> list[Scenario]:
    """Every ``*.yaml`` scenario in ``folder`` (optionally one tier), sorted by id (T0.1, T0.2, ..., T0.10)."""
    out = [load_scenario(p) for p in sorted(Path(folder).glob("*.yaml"))]
    if tier is not None:
        out = [s for s in out if s.tier == tier]
    return sorted(out, key=_id_key)
