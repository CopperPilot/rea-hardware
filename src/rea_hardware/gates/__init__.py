"""Deterministic gates. Each gate reads design files and writes evidence; none trusts agent claims.

A gate returns PASS, WARN, FAIL, SKIP (prerequisite missing) or ERROR (could not produce a
trustworthy answer). ERROR never counts as passing.
"""

from __future__ import annotations

import json
import time
import traceback
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

from ..spec import Spec, validate_file

STAGES = ("scope", "sourcing", "electrical", "mechanical", "integration", "package", "release")


@dataclass
class Finding:
    severity: str  # error | warning | info
    message: str
    where: str = ""
    fix: str = ""


@dataclass
class GateResult:
    id: str
    stage: str
    title: str
    status: str = "PASS"
    findings: list[Finding] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    evidence: list[str] = field(default_factory=list)
    seconds: float = 0.0

    def error(self, message: str, where: str = "", fix: str = "") -> None:
        self.findings.append(Finding("error", message, where, fix))
        self.status = "FAIL"

    def warn(self, message: str, where: str = "", fix: str = "") -> None:
        self.findings.append(Finding("warning", message, where, fix))
        if self.status == "PASS":
            self.status = "WARN"

    def info(self, message: str, where: str = "") -> None:
        self.findings.append(Finding("info", message, where))

    @property
    def ok(self) -> bool:
        return self.status in ("PASS", "WARN")


class Skip(Exception):
    pass


@dataclass
class Context:
    workspace: Path
    offline: bool = False
    _spec: Spec | None = None
    _spec_problems: list[str] | None = None
    cache: dict = field(default_factory=dict)

    @property
    def build(self) -> Path:
        p = self.workspace / "build" / "rea"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def spec(self) -> Spec:
        if self._spec_problems is None:
            self._spec, self._spec_problems = validate_file(self.workspace)
        if self._spec is None:
            raise Skip("rea/spec.yaml is missing or invalid")
        return self._spec

    def fab(self) -> dict:
        if "fab" not in self.cache:
            try:
                name = self.spec().fab.profile
            except Skip:
                name = "jlcpcb"
            self.cache["fab"] = load_fab_profile(name, self.workspace)
        return self.cache["fab"]

    def project(self):
        from ..kicad import KiCadError, find_project

        if "project" not in self.cache:
            try:
                self.cache["project"] = find_project(self.workspace)
            except KiCadError as exc:
                raise Skip(str(exc)) from exc
        return self.cache["project"]


def load_fab_profile(name: str, workspace: Path | None = None) -> dict:
    if workspace is not None:
        local = workspace / "fab" / f"{name}.yaml"
        if local.exists():
            return yaml.safe_load(local.read_text())
    path = Path(__file__).resolve().parent.parent / "fab_profiles" / f"{name}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"unknown fab profile '{name}'")
    return yaml.safe_load(path.read_text())


GateFn = Callable[[Context, GateResult], None]
REGISTRY: dict[str, tuple[str, str, GateFn]] = {}


def gate(gate_id: str, stage: str, title: str):
    def deco(fn: GateFn) -> GateFn:
        REGISTRY[gate_id] = (stage, title, fn)
        return fn

    return deco


def run_gate(ctx: Context, gate_id: str) -> GateResult:
    stage, title, fn = REGISTRY[gate_id]
    res = GateResult(gate_id, stage, title)
    t0 = time.monotonic()
    try:
        fn(ctx, res)
    except Skip as exc:
        res.status = "SKIP"
        res.findings.append(Finding("info", str(exc)))
    except Exception as exc:  # noqa: BLE001 - a crashing gate is an ERROR, never a pass
        res.status = "ERROR"
        res.findings.append(Finding("error", f"{type(exc).__name__}: {exc}", fix=traceback.format_exc(limit=3)))
    res.seconds = round(time.monotonic() - t0, 2)
    return res


def select(stages: list[str] | None = None, only: list[str] | None = None) -> list[str]:
    _load_all()
    ids = sorted(REGISTRY, key=lambda g: STAGES.index(REGISTRY[g][0]))
    if only:
        unknown = [g for g in only if g not in REGISTRY]
        if unknown:
            raise KeyError(f"unknown gates: {unknown}; known: {sorted(REGISTRY)}")
    if stages or only:
        return [g for g in ids if (stages and REGISTRY[g][0] in stages) or (only and g in only)
                or (stages and g == "spec.locked" and set(stages) - {"scope"})]
    return ids


def run_gates(workspace: str | Path, stages: list[str] | None = None, only: list[str] | None = None,
              offline: bool = False, write: bool = True) -> dict:
    ctx = Context(Path(workspace).resolve(), offline=offline)
    results = [run_gate(ctx, gid) for gid in select(stages, only)]
    verdict = "PASS"
    if any(r.status in ("FAIL", "ERROR") for r in results):
        verdict = "FAIL"
    elif any(r.status == "SKIP" for r in results):
        verdict = "INCOMPLETE"
    report = {
        "schema": "rea-hardware/gates/v1",
        "workspace": str(ctx.workspace),
        "verdict": verdict,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "counts": {s: sum(1 for r in results if r.status == s) for s in ("PASS", "WARN", "FAIL", "ERROR", "SKIP")},
        "results": [asdict(r) for r in results],
    }
    if write:
        out = ctx.build / "gates.json"
        if stages or only:
            out = ctx.build / f"gates-{'-'.join(only or stages)}.json"[:200]
        out.write_text(json.dumps(report, indent=2))
        report["report_path"] = str(out)
    return report


def format_report(report: dict, verbose: bool = False) -> str:
    lines = [f"verdict: {report['verdict']}  {report['counts']}"]
    for r in report["results"]:
        lines.append(f"[{r['status']:5}] {r['id']:22} {r['title']} ({r['seconds']}s)")
        show = [f for f in r["findings"] if verbose or f["severity"] == "error" or r["status"] in ("SKIP", "ERROR")]
        for f in show[:12]:
            where = f" @ {f['where']}" if f["where"] else ""
            fix = f"\n          fix: {f['fix']}" if f.get("fix") and f["severity"] == "error" and r["status"] != "ERROR" else ""
            lines.append(f"        - {f['severity']}: {f['message']}{where}{fix}")
        if len(show) > 12:
            lines.append(f"        ... {len(show) - 12} more (see {report.get('report_path', 'gates.json')})")
    return "\n".join(lines)


def _load_all() -> None:
    from . import electrical, mechanical, package, scope, sourcing  # noqa: F401
