"""Mechanical gates: printable meshes, envelope, openings, collisions (seated and along insertion paths)."""

from __future__ import annotations

import json

import numpy as np

from .. import mech
from . import Context, GateResult, gate


def _scene(ctx: Context, res: GateResult, require_pcba: bool):
    key = f"scene:{require_pcba}"
    if key not in ctx.cache:
        spec = ctx.spec()
        parts, notes = mech.load_scene(ctx.workspace, spec, ctx.build, require_pcba=require_pcba)
        ctx.cache[key] = (parts, notes)
    parts, notes = ctx.cache[key]
    for n in notes:
        if n.startswith("missing"):
            res.error(n)
        else:
            res.info(n)
    return parts


@gate("mech.meshes", "mechanical", "Enclosure parts exist, are closed solids, and fit the envelope")
def meshes_gate(ctx: Context, res: GateResult) -> None:
    spec = ctx.spec()
    parts = _scene(ctx, res, require_pcba=False)
    lo, hi = [], []
    for ep in spec.enclosure.parts:
        p = parts.get(ep.id)
        if p is None:
            continue
        m = p.mesh
        bodies = p.bodies or [m]
        open_bodies = [i for i, b in enumerate(bodies) if not b.is_watertight]
        if open_bodies:
            res.error(f"{ep.id}: {len(open_bodies)}/{len(bodies)} bodies are not watertight", ep.file,
                      "use manifold3d booleans; never swallow boolean failures")
        if m.volume <= 0:
            res.error(f"{ep.id}: non-positive volume ({m.volume:.1f} mm^3); normals inverted or empty", ep.file)
        if len(m.faces) > 600_000:
            res.warn(f"{ep.id}: {len(m.faces)} faces; decimate for printing/rendering", ep.file)
        if ep.in_envelope and ep.role != "strap":
            lo.append(m.bounds[0])
            hi.append(m.bounds[1])
        res.metrics[ep.id] = {"faces": int(len(m.faces)), "bodies": len(bodies),
                              "extents": [round(float(x), 2) for x in m.extents]}
    if not lo:
        res.error("no enclosure meshes loaded (or every part is excluded from the envelope)")
        return
    ext = np.max(hi, axis=0) - np.min(lo, axis=0)
    env = spec.envelope
    target = np.array([env.width_mm, env.height_mm, env.depth_mm])
    res.metrics["assembled_extents_mm"] = [round(float(x), 2) for x in ext]
    tol = np.maximum(1.0, 0.04 * target)
    for axis, name in enumerate(("width", "height", "depth")):
        if abs(ext[axis] - target[axis]) > tol[axis]:
            res.error(f"assembled {name} {ext[axis]:.1f} mm differs from the spec envelope {target[axis]:.1f} mm "
                      f"by more than {tol[axis]:.1f} mm")


@gate("mech.openings", "mechanical", "Every front/rear/edge feature has an opening in the shell")
def openings_gate(ctx: Context, res: GateResult) -> None:
    spec = ctx.spec()
    parts = _scene(ctx, res, require_pcba=False)
    tested = 0
    for f in spec.fidelity.must_match:
        if f.implement == "none" or f.kind not in ("display", "button", "port", "switch", "sensor", "led", "window"):
            continue
        blocked = mech.opening_blocked(parts, spec, f)
        if blocked is None:
            continue
        tested += 1
        if blocked:
            res.error(f"feature {f.id} ({f.name}, {f.view} view at {f.center_mm}) is covered by shell material",
                      f.id, "cut the opening in the shell, or fix envelope.front_origin_world_mm / center_mm")
    res.metrics["features_tested"] = tested
    open_only = [f.id for f in spec.fidelity.must_match if f.pose == "open"]
    if open_only:
        res.info(f"use-pose features left to the judge's open renders: {open_only}")
        if not spec.articulations:
            res.error(f"features {open_only} are marked pose: open but the spec has no articulations")
    if tested == 0:
        res.warn("no feature openings could be tested (add center_mm to must_match features)")


def _assembly(ctx: Context, res: GateResult, require_pcba: bool) -> None:
    spec = ctx.spec()
    parts = _scene(ctx, res, require_pcba=require_pcba)
    if "pcba" in parts and parts["pcba"].proxy:
        res.warn("checked against a bare-board proxy; re-run after the KiCad PCB exists")
    # 0. The checker must be able to fail.
    probe = min((p.mesh for p in parts.values() if len(p.mesh.faces) > 0), key=lambda m: len(m.faces))
    err = mech.self_test(probe)
    if err:
        res.status = "ERROR"
        res.error(err)
        return
    res.info("self-test passed: planted overlap detected, planted 0.5 mm gap measured")
    floors = spec.enclosure.pair_floors_mm
    default_floor = spec.enclosure.clearance_floor_mm
    report = {"pairs": [], "sweeps": [], "bodies": {}}
    # 1. Seated: every pair of parts.
    for pr in mech.seated_pairs(parts, spec):
        floor = floors.get(f"{pr.a}|{pr.b}", floors.get(f"{pr.b}|{pr.a}", default_floor))
        report["pairs"].append(pr.__dict__)
        where = ""
        if pr.point and "pcba" in (pr.a, pr.b):
            ref = mech.nearest_footprint(ctx.workspace, np.asarray(pr.point))
            where = f"near {ref}" if ref else ""
        if pr.colliding:
            if pr.allowed_touch and pr.depth <= mech.SEAT_TOUCH_DEPTH_MM:
                continue
            res.error(f"seated: {pr.a} intersects {pr.b} by {pr.depth:.2f} mm at {np.round(pr.point, 1).tolist() if pr.point else '?'}",
                      where, "move/resize geometry; do not shrink purchased-part models or loosen floors")
        elif not pr.allowed_touch and pr.distance < floor:
            res.error(f"seated: {pr.a} to {pr.b} clearance {pr.distance:.3f} mm < floor {floor} mm", where)
    # 2. Bodies inside one file (e.g. all buttons in one STL).
    for pid, p in parts.items():
        if p.kind != "enclosure":
            continue
        bad = mech.body_overlaps(p, default_floor)
        report["bodies"][pid] = bad
        for i, j, d in bad[:8]:
            res.error(f"{pid}: bodies {i} and {j} are {d:.2f} mm apart (< {default_floor} mm)")
    # 3. Insertion paths, in assembly order, against everything already installed.
    for h in mech.sweep_assembly(parts, spec):
        report["sweeps"].append(h.__dict__)
        res.error(f"path: {h.part} hits already-installed {h.obstacle} {h.offset_mm} mm before seating",
                  h.part, "change the assembly order, the insertion direction, or the geometry")
    # 4. Hinged groups swing from closed to their use pose without running into anything.
    report["swings"] = []
    for h in mech.sweep_articulations(parts, spec):
        report["swings"].append(h.__dict__)
        res.error(f"hinge: {h.part} ({h.articulation}) hits {h.obstacle} at {h.angle_deg} deg "
                  f"(depth {h.depth_mm} mm)", h.part,
                  "check the hinge pivot/axis sign, add clearance at the hinge, or reduce open_deg")
    if spec.articulations:
        res.metrics["articulations"] = len(spec.articulations)
    out = ctx.build / f"assembly-{'final' if require_pcba else 'draft'}.json"
    out.write_text(json.dumps(report, indent=1, default=float))
    res.evidence.append(str(out.relative_to(ctx.workspace)))
    res.metrics.update(parts=len(parts), pairs=len(report["pairs"]), sweep_hits=len(report["sweeps"]),
                       min_clearance_mm=round(min((p["distance"] for p in report["pairs"] if not p["colliding"]), default=-1), 3))


@gate("mech.assembly", "mechanical", "Draft assembly: no collisions seated or along insertion paths")
def assembly_draft(ctx: Context, res: GateResult) -> None:
    _assembly(ctx, res, require_pcba=False)


@gate("integration.assembly", "integration", "Final assembly with the KiCad-exported PCBA: no collisions")
def assembly_final(ctx: Context, res: GateResult) -> None:
    _assembly(ctx, res, require_pcba=True)


@gate("mech.dfm", "mechanical", "Each enclosure part is manufacturable by its process (walls, build size)")
def dfm_gate(ctx: Context, res: GateResult) -> None:
    from .. import mechfab

    spec = ctx.spec()
    parts = _scene(ctx, res, require_pcba=False)
    for ep in spec.enclosure.parts:
        p = parts.get(ep.id)
        if p is None:
            continue
        proc = mechfab.part_process(ep, spec.enclosure.process)
        prof = mechfab.PROCESSES.get(proc)
        if prof is None:
            res.error(f"{ep.id}: unknown process '{proc}'", fix=f"one of {sorted(mechfab.PROCESSES)}")
            continue
        ext = sorted(float(x) for x in p.mesh.extents)
        lim = sorted(prof["max_mm"])
        if any(e > m for e, m in zip(ext, lim, strict=True)):
            res.error(f"{ep.id}: {'x'.join(f'{e:.0f}' for e in ext)} mm exceeds {proc} build/stock size "
                      f"{'x'.join(str(m) for m in lim)} mm", ep.file, "split the part or change process")
        if ep.role in ("strap",) and proc in ("fdm", "sla", "mjf") and not ep.material:
            res.warn(f"{ep.id}: printed strap without a flexible material (set material, e.g. TPU)")
        t = mechfab.wall_thickness(p.mesh)
        if len(t) < 20:
            continue
        p2 = float(np.percentile(t, 2))
        res.metrics[ep.id] = {"process": proc, "wall_p2_mm": round(p2, 2), "wall_median_mm": round(float(np.median(t)), 2)}
        if p2 + 1e-6 < prof["min_wall_mm"] * 0.9:
            res.error(f"{ep.id}: thinnest walls ~{p2:.2f} mm (2nd percentile) are below the {proc} minimum "
                      f"{prof['min_wall_mm']} mm", ep.file, f"thicken walls/ribs (source: {prof['source']})")
