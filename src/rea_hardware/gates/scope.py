"""Scope gates: the spec contract, inputs, brand hygiene."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from . import Context, GateResult, NotApplicable, Skip, gate

TEXT_SUFFIXES = {".md", ".txt", ".yaml", ".yml", ".json", ".py", ".kicad_sch", ".kicad_pcb", ".kicad_pro",
                 ".kicad_sym", ".kicad_mod", ".csv", ".toml", "Makefile", ".html"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
# Folders brand.clean never reads: owner inputs, pipeline records, build output, and the agent's scratch
# (.copperpilot/tmp held copies of the board; flip-phone 11 Nov failed scope four times on those copies).
BRAND_SKIP_DIRS = {"inputs", "rea", "build", ".git", ".copperpilot"}
# Sourcing fields name the part's maker, not the product: a Samsung capacitor's LCSC datasheet link and
# "Manufacturer" field are not a Samsung mark on a phone. Strip them from KiCad files before matching.
_SOURCING_FIELD = re.compile(
    r'\((?:property\s+)?"?(?:datasheet|manufacturer|mfr|mfg|mpn|lcsc|lcsc part|supplier|supplier part|'
    r'manufacturer part number|mfr part|mf)"?\s+"[^"]*"', re.IGNORECASE)
_DATASHEET_TOKEN = re.compile(r'\(datasheet\s+"[^"]*"\)', re.IGNORECASE)


def _brand_text(path: Path, text: str) -> str:
    if path.suffix.startswith(".kicad_"):
        text = _DATASHEET_TOKEN.sub("", _SOURCING_FIELD.sub("", text))
    return text


@gate("spec.valid", "scope", "Scope contract rea/spec.yaml is complete and consistent")
def spec_valid(ctx: Context, res: GateResult) -> None:
    rea = ctx.workspace / "rea"
    if (rea / "system.yaml").exists() and not (rea / "spec.yaml").exists():
        # v166 (Builder z426gw4uz6wf, issue spd2wfncqstb): a multi-module system has no spec of its own; each module's
        # spec is checked in its workspace (system.modules). A FAIL here, written before the scope agent chose a system,
        # stayed in the build's check list as "spec.valid: rea/spec.yaml not found".
        raise NotApplicable("a multi-module system (rea/system.yaml): each module has its own rea/spec.yaml")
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
    prompt_p = ctx.workspace / "inputs" / "prompt.md"
    prompt = prompt_p.read_text() if prompt_p.exists() else ""
    if not spec.requirements:
        res.error("spec.requirements is empty: list every explicit ask in inputs/prompt.md with how it is met",
                  fix="one entry per ask (function, compatibility, size, controls, battery, connectivity)")
    for r in spec.requirements:
        if len(r.how_met.strip()) < 8:
            res.error(f"requirement {r.id} has no concrete how_met", r.id)
    res.metrics["requirements"] = len(spec.requirements)
    res.metrics["prompt_chars"] = len(prompt)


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


def mask_mark(mark: str) -> str:
    """'samsung' -> 's*****g': enough for the agent to know which mark, without writing it into reports."""
    m = mark.strip()
    return m[0] + "*" * (len(m) - 2) + m[-1] if len(m) > 2 else "*" * len(m)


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
        if rel.parts[0] in BRAND_SKIP_DIRS or (path.suffix not in TEXT_SUFFIXES and path.name not in TEXT_SUFFIXES):
            continue
        try:
            text = _brand_text(path, path.read_text(errors="ignore")).lower()
        except OSError:
            continue
        for mark, pat in pats:
            m = pat.search(text)
            if m:
                hits += 1
                line = text.count("\n", 0, m.start()) + 1
                # never print the mark itself: the README's gate table quotes these messages, and an unmasked mark
                # there failed the next run on its own report (flip phone, 13 Nov)
                res.error(f"brand mark '{mask_mark(mark)}' appears in {rel} (line {line})", f"{rel}:{line}",
                          "replace with a generic description")
    res.metrics["hits"] = hits


# Paths of the spec that no later phase may change: they are what the photos and the electrical design
# were measured/built against. Everything else may change only with a reason in rea/spec_changes.yaml.
PROTECTED = ("product", "fidelity.must_match", "fab", "electrical", "board", "bom", "purchased")
# Spec sections the mechanical agent owns. A board agent's own check (stages electrical/sourcing) only warns on an
# unexplained change there: desktop i17's case agent switched both shells to MJF mid-turn, and the front_ui board
# agent - running in parallel - was told to fix it (it could only revert the case agent's work).
MECH_OWNED = ("enclosure", "assembly", "band", "fidelity", "actuators")
# Fields that name what a gate measures. Emptying one switches the gate off, whatever reason is written: band i7
# cleared band.charger_contacts ("clear direct PCBA ref contact distance check because ...") and integration.band
# stopped checking that the charger meets the contacts (it sat 5.6 mm away).
CHECK_SUBJECTS = ("band.", "actuators", "fidelity.dimensions")
# ...and any placement's `feature` link (desktop i17's front board dropped J_SD1 -> F_SD_SLOT during fixes, so the
# port and mating gates had no connector to check for the SD slot and skipped it).


def _flatten(d, prefix=""):
    out = {}
    if isinstance(d, dict):
        for k, v in d.items():
            out.update(_flatten(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(d, list):
        for i, v in enumerate(d):
            key = v.get("id") or v.get("ref") or v.get("part") or str(i) if isinstance(v, dict) else str(i)
            out.update(_flatten(v, f"{prefix}[{key}]"))
    else:
        out[prefix] = d
    return out


BOARD_WALL_MM = 1.0


def _rounded(x0: float, y0: float, x1: float, y1: float, r: float):
    from shapely.geometry import box

    b = box(x0, y0, x1, y1)
    r = min(r, (x1 - x0) / 2 - 1e-6, (y1 - y0) / 2 - 1e-6)
    return b.buffer(-r, join_style="mitre").buffer(r, quad_segs=32) if r > 0 else b


def board_outlines(spec) -> list[tuple[str, object]]:
    """(board id, world XY outline) for every board lying parallel to the front (normal along world Z)."""
    from shapely import affinity

    from ..mech import board_transform

    out = [("main", affinity.scale(_rounded(0, 0, spec.board.width_mm, spec.board.height_mm,
                                            spec.board.corner_radius_mm), 1, -1, origin=(0, 0)))]
    for sb in spec.sub_boards:
        m = board_transform(sb)
        if abs(abs(float(m[2, 2])) - 1) > 1e-3:
            continue  # standing boards are checked in 3D (mech.assembly)
        flat = affinity.scale(_rounded(0, 0, sb.width_mm, sb.height_mm, sb.corner_radius_mm), 1, -1, origin=(0, 0))
        out.append((sb.id, affinity.affine_transform(flat, [m[0, 0], m[0, 1], m[1, 0], m[1, 1], m[0, 3], m[1, 3]])))
    return out


@gate("scope.board_fits", "scope", "Every board fits inside the product's rounded outline, inside its wall")
def board_fits_gate(ctx: Context, res: GateResult) -> None:
    """Tablet i1 put its mainboard's square corner 2 mm from a 14 mm-radius outline corner; the enclosure agent then
    cut the case corners to 5.2 mm to make it fit, and the product no longer looked like the reference."""
    spec = ctx.spec()
    env = spec.envelope
    if not env.front_origin_world_mm:
        raise Skip("no envelope.front_origin_world_mm")
    ox, oy = env.front_origin_world_mm[:2]
    inner = _rounded(ox, oy - env.height_mm, ox + env.width_mm, oy, env.corner_radius_mm).buffer(-BOARD_WALL_MM)
    from shapely.geometry import Point

    boards = board_outlines(spec)
    for bid, poly in boards:
        out = poly.difference(inner)
        if out.area > 0.05:
            far = max((inner.exterior.distance(Point(c)) for c in poly.exterior.coords if not inner.contains(Point(c))),
                      default=0.0)
            res.error(f"board {bid} reaches {far:.1f} mm past the inside of the {BOARD_WALL_MM} mm wall "
                      f"({out.area:.1f} mm2 outside; outline corners r={env.corner_radius_mm} mm)", bid,
                      "radius or clip the board corner (corner_radius_mm), or move/shrink the board; do not shrink "
                      "the outline's corner radius")
    res.metrics["boards"] = len(boards)


@gate("spec.locked", "release", "Scope contract unchanged since scope (or changes justified)")
def spec_locked(ctx: Context, res: GateResult) -> None:
    import yaml

    locked = ctx.workspace / "rea" / "spec.locked.yaml"
    if not locked.exists():
        raise Skip("spec not locked yet (locked when the scope phase passes)")
    before = _flatten(yaml.safe_load(locked.read_text()))
    after = _flatten(yaml.safe_load((ctx.workspace / "rea" / "spec.yaml").read_text()))
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k)
                     and not k.endswith(("description", "derivation", "notes", "note", "color")))
    reasons_p = ctx.workspace / "rea" / "spec_changes.yaml"
    reasons = yaml.safe_load(reasons_p.read_text()) if reasons_p.exists() else {}
    reasons = reasons or {}
    res.metrics["changed_keys"] = len(changed)
    board_only = bool(ctx.stages) and set(ctx.stages) <= {"electrical", "sourcing"}
    for k in changed:
        top = k.split("[")[0]
        emptied = before.get(k) not in (None, "", [], {}) and after.get(k) in (None, "", [], {})
        if emptied and (any(k.startswith(p) for p in CHECK_SUBJECTS) or k.endswith(".feature")):
            res.error(f"spec field emptied after scope: {k} (was {before.get(k)!r}); a gate measures it, so emptying "
                      "it switches the check off", k,
                      "restore it and meet the check (move or resize the part); if the design truly changed, give the "
                      "new value, not an empty one")
        elif any(top == p or top.startswith(p + ".") or k.startswith(p) for p in PROTECTED):
            res.error(f"protected spec field changed after scope: {k}: {before.get(k)!r} -> {after.get(k)!r}", k,
                      "restore it; the photos/PCB were built against it. If it is truly impossible, write rea/blockers.md")
        elif not any(k.startswith(str(r)) for r in reasons):
            if board_only and top.split(".")[0] in MECH_OWNED:
                res.warn(f"spec field changed without a reason: {k} (owned by the mechanical agent; its gates and "
                         "the final gates check it - leave it alone)", k)
            else:
                res.error(f"spec field changed without a reason: {k}", k,
                          "add `<field>: <why>` to rea/spec_changes.yaml, or restore the value")
