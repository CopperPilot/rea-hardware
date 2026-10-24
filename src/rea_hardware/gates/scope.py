"""Scope gates: the spec contract, inputs, brand hygiene."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from . import Context, GateResult, Skip, gate

TEXT_SUFFIXES = {".md", ".txt", ".yaml", ".yml", ".json", ".py", ".kicad_sch", ".kicad_pcb", ".kicad_pro",
                 ".kicad_sym", ".kicad_mod", ".csv", ".toml", "Makefile", ".html"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


@gate("spec.valid", "scope", "Scope contract rea/spec.yaml is complete and consistent")
def spec_valid(ctx: Context, res: GateResult) -> None:
    try:
        spec = ctx.spec()
    except Skip:
        for p in ctx._spec_problems or ["rea/spec.yaml missing"]:
            res.error(p, "rea/spec.yaml", "fix the spec to match schema rea-hardware/spec/v1 (rea-hw spec-schema)")
        return
    for p in ctx._spec_problems or []:
        res.error(p, "rea/spec.yaml")
    mm = spec.fidelity.must_match
    res.metrics.update(
        must_match=len(mm),
        blocks=len(spec.electrical.blocks),
        placements=len(spec.board.placement),
        purchased=len(spec.purchased),
        enclosure_parts=len(spec.enclosure.parts),
        assembly_steps=len(spec.assembly),
    )
    if len(mm) < 3:
        res.error("fewer than 3 must-match features; the photo has not been turned into measurable targets")
    unlocated = [f.id for f in mm if f.view != "any" and (f.center_mm is None or f.size_mm is None)]
    if unlocated:
        res.warn(f"features without position/size: {unlocated}")
    for f in mm:
        if f.implement in ("pcb", "pcb+case") and not any(p.feature == f.id for p in spec.board.placement):
            res.error(f"feature {f.id} ({f.name}) is implemented on the PCB but has no board.placement entry",
                      fix="add a placement row tying the PCB part to this feature")
    if not spec.decisions:
        res.warn("no recorded decisions; record the defaults chosen for ambiguous requirements")


@gate("inputs.present", "scope", "Input images and prompt are inside the workspace")
def inputs_present(ctx: Context, res: GateResult) -> None:
    inputs = ctx.workspace / "inputs"
    imgs = [p for p in inputs.glob("*") if p.suffix.lower() in IMAGE_SUFFIXES] if inputs.exists() else []
    res.metrics["images"] = len(imgs)
    if not imgs:
        res.error("no reference images under inputs/")
    if not (inputs / "prompt.md").exists():
        res.warn("inputs/prompt.md missing")


def _tracked_files(ws: Path) -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ws, capture_output=True,
                             text=True, timeout=60)
        if out.returncode == 0:
            return [ws / line for line in out.stdout.splitlines() if line]
    except (OSError, subprocess.SubprocessError):
        pass
    return [p for p in ws.rglob("*") if p.is_file() and ".git" not in p.parts]


@gate("brand.clean", "scope", "No third-party brand marks in names, silkscreen, case or docs")
def brand_clean(ctx: Context, res: GateResult) -> None:
    spec = ctx.spec()
    marks = [m for m in spec.fidelity.brand_marks_excluded if len(m.strip()) >= 3]
    extra = ctx.workspace / "rea" / "brand_denylist.txt"
    if extra.exists():
        marks += [line.strip() for line in extra.read_text().splitlines() if len(line.strip()) >= 3]
    if not marks:
        res.warn("spec.fidelity.brand_marks_excluded is empty; list the logos/model names seen in the photos")
        return
    pats = [(m, re.compile(r"(?<![a-z0-9])" + re.escape(m.lower()) + r"(?![a-z0-9])")) for m in marks]
    hits = 0
    for path in _tracked_files(ctx.workspace):
        rel = path.relative_to(ctx.workspace)
        if rel.parts[0] in {"inputs", "rea", "build", ".git"} or (path.suffix not in TEXT_SUFFIXES and path.name not in TEXT_SUFFIXES):
            continue
        try:
            text = path.read_text(errors="ignore").lower()
        except OSError:
            continue
        for mark, pat in pats:
            if pat.search(text):
                hits += 1
                res.error(f"brand mark '{mark}' appears in {rel}", str(rel), "replace with a generic description")
    res.metrics["hits"] = hits
