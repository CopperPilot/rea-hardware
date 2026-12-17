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

STAGES = ("scope", "sourcing", "electrical", "review", "mechanical", "integration", "package", "release", "system")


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

class NotApplicable(Exception):
    """The gate does not apply to this product (e.g. system gates on a single device): PASS with a note."""



@dataclass
class Context:
    workspace: Path
    offline: bool = False
    board_filter: str | None = None
    stages: tuple[str, ...] = ()  # the stages this run was asked for (empty: all)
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
        """The main board's KiCad project."""
        boards = {b[0]: b for b in self.boards(apply_filter=False)}
        if "main" not in boards:
            raise Skip("no main-board KiCad project")
        return boards["main"][1]

    def boards(self, apply_filter: bool = True) -> list[tuple]:
        """[(board_id, Project, BoardSpec | None, layers)] for every board that has a KiCad project."""
        from ..kicad import find_projects

        key = "boards"
        if key not in self.cache:
            try:
                spec = self.spec()
                specs = spec.boards()
                projects = find_projects(self.workspace, spec.product.slug, [b.id for b in spec.sub_boards])
            except Skip:
                specs = []
                projects = find_projects(self.workspace)
            by_id = {bid: (bs, layers) for bid, bs, layers in specs}
            out = []
            for bid, proj in projects.items():
                bs, layers = by_id.get(bid, (None, 2))
                out.append((bid, proj, bs, layers))
            missing = [bid for bid in by_id if bid not in projects]
            self.cache[key] = (out, missing)
        out, missing = self.cache[key]
        if apply_filter and self.board_filter:
            out = [b for b in out if b[0] == self.board_filter]
        if not out:
            raise Skip("no KiCad project" + (f" for board {self.board_filter}" if self.board_filter else ""))
        return out

    def missing_boards(self) -> list[str]:
        try:
            self.boards(apply_filter=False)
        except Skip:
            pass
        return self.cache.get("boards", ([], []))[1]


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_fab_profile(name: str, workspace: Path | None = None) -> dict:
    """The packaged profile, with the workspace's copy (fab/<name>.yaml, written at init and possibly edited for
    this design) laid over it: keys the package gained later (camera i1: Lion's BOM format) still apply."""
    path = Path(__file__).resolve().parent.parent / "fab_profiles" / f"{name}.yaml"
    base = yaml.safe_load(path.read_text()) if path.exists() else None
    if workspace is not None:
        local = workspace / "fab" / f"{name}.yaml"
        if local.exists():
            over = yaml.safe_load(local.read_text()) or {}
            return _merge(base, over) if base else over
    if base is None:
        raise FileNotFoundError(f"unknown fab profile '{name}'")
    return base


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
    except NotApplicable as exc:
        res.status = "PASS"
        res.findings.append(Finding("info", f"not applicable: {exc}"))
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
                or (stages and g == "spec.locked" and set(stages) & {"electrical", "sourcing", "mechanical", "integration", "package"})]
    return ids


def run_gates(workspace: str | Path, stages: list[str] | None = None, only: list[str] | None = None,
              offline: bool = False, write: bool = True, board: str | None = None) -> dict:
    ctx = Context(Path(workspace).resolve(), offline=offline, board_filter=board, stages=tuple(stages or ()))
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
        if stages or only or board:
            name = "-".join((only or []) + (stages or [])) + (f"-{board}" if board else "")
            out = ctx.build / f"gates-{name}.json"[:200]
        out.write_text(json.dumps(report, indent=2))
        report["report_path"] = str(out)
    return report


def format_report(report: dict, verbose: bool = False) -> str:
    lines = [f"verdict: {report['verdict']}  {report['counts']}"]
    for r in report["results"]:
        lines.append(f"[{r['status']:5}] {r['id']:22} {r['title']} ({r['seconds']}s)")
        show = [f for f in r["findings"] if verbose or f["severity"] in ("error", "note") or r["status"] in ("SKIP", "ERROR")]
        for f in show[:12]:
            where = f" @ {f['where']}" if f["where"] else ""
            fix = f"\n          fix: {f['fix']}" if f.get("fix") and f["severity"] == "error" and r["status"] != "ERROR" else ""
            lines.append(f"        - {f['severity']}: {f['message']}{where}{fix}")
        if len(show) > 12:
            lines.append(f"        ... {len(show) - 12} more (see {report.get('report_path', 'gates.json')})")
    return "\n".join(lines)


def _load_all() -> None:
    from . import (critical, ddr, electrical, fabrication, heights, mechanical, package, routing, schematic, scope,  # noqa: F401
                   sourcing, system)
