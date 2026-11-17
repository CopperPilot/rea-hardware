"""Mechanical gates: printable meshes, envelope, openings, collisions (seated and along insertion paths)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import trimesh

from .. import mech
from . import Context, GateResult, NotApplicable, gate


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


def _cm5_reference(ws: Path) -> Path | None:
    found = sorted(ws.glob("hardware/**/rea_refs.3dshapes/CM5_module.stl"))
    return found[0] if found else None


@gate("mech.meshes", "mechanical", "Enclosure parts exist, are closed solids, and fit the envelope")
def meshes_gate(ctx: Context, res: GateResult) -> None:
    spec = ctx.spec()
    parts = _scene(ctx, res, require_pcba=False)
    from ..refs import DETECT

    for pp in spec.purchased:
        text = f"{pp.id} {pp.description} {pp.mpn}"
        if DETECT["cm5"].search(text) and pp.id in parts:
            # Owner, laptop i11: the CM5 was a stand-in box. Laptop i12 then drew its own 11k-face block at the
            # spec's dims (square corners, no mounting holes), which beat a face-count rule: compare the shape.
            bad = mech.differs_from_reference(ctx.workspace / (pp.model or ""), _cm5_reference(ctx.workspace))
            if bad:
                res.error(f"purchased {pp.id} is not the real Compute Module 5 model ({bad}): use "
                          "rea_refs.3dshapes/CM5_module.stl from `rea-hw ref cm5 <project>` unchanged (copy it under "
                          "case/purchased/ and set `model`; pose it with the part's pose, not by editing the mesh)",
                          pp.id)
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
    # Bought parts with a detailed model: closed, seated inside their datasheet box, and not shrunk.
    for pp in spec.purchased:
        p = parts.get(pp.id)
        if not pp.model or p is None or p.proxy:
            continue
        box_lo = np.asarray(pp.position_mm, float)
        box_hi = box_lo + np.asarray(pp.dims_mm, float)
        mlo, mhi = p.mesh.bounds
        if not p.mesh.is_watertight:
            res.error(f"{pp.id}: model {pp.model} is not watertight", pp.model)
        if np.any(mlo < box_lo - 0.5) or np.any(mhi > box_hi + 0.5):
            res.error(f"{pp.id}: model {pp.model} spans {np.round(mlo, 1).tolist()}..{np.round(mhi, 1).tolist()}, "
                      f"outside its datasheet box {np.round(box_lo, 1).tolist()}..{np.round(box_hi, 1).tolist()}",
                      pp.model, "build the model from the drawing, seated at position_mm, within dims_mm")
        short = [i for i in range(3) if (mhi - mlo)[i] < 0.9 * pp.dims_mm[i] - 0.5]
        if short:
            res.error(f"{pp.id}: model is smaller than its datasheet dims on axes {short} "
                      f"({np.round(mhi - mlo, 1).tolist()} vs {pp.dims_mm})", pp.model)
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


# Front/rear windows whose visible size is the look (camera lens, flash, sensor, LED, RF window). Tablet i1's 10 mm
# round camera was cut as a 39.5 x 9 mm slot and nothing measured it.
OPENING_SIZE_KINDS = ("sensor", "led", "window")
OPENING_SIZE_TOL_MM = 2.0
OPENING_SIZE_TOL = 0.25
OPENING_OFFSET_MM = 1.5


@gate("mech.openings", "mechanical", "Every front/rear/edge feature has an opening in the shell, at its size")
def openings_gate(ctx: Context, res: GateResult) -> None:
    spec = ctx.spec()
    parts = _scene(ctx, res, require_pcba=False)
    tested = 0
    for f in spec.fidelity.must_match:
        if f.implement == "none" or f.kind not in ("display", "button", "port", "switch", "sensor", "led", "window"):
            continue
        bad = mech.port_against_board(spec, f)
        if bad:
            res.error(f"feature {f.id} ({f.name}): {bad}", f.id)
        blocked = mech.opening_blocked(parts, spec, f)
        if blocked is None:
            continue
        tested += 1
        if blocked:
            res.error(f"feature {f.id} ({f.name}, {f.view} view at {f.center_mm}) is covered by shell material",
                      f.id, "cut the opening in the shell, or fix envelope.front_origin_world_mm / center_mm")
        elif f.kind in OPENING_SIZE_KINDS:
            ext = mech.opening_extent(parts, spec, f)
            if ext is None:
                continue
            res.metrics[f"opening:{f.id}"] = ext["size"]
            for axis, want, have, off in zip("uv", f.size_mm[:2], ext["size"], ext["offset"], strict=False):
                if have > want + max(OPENING_SIZE_TOL_MM, OPENING_SIZE_TOL * want):
                    res.error(f"feature {f.id} ({f.name}): the opening is {ext['size'][0]:.1f} x {ext['size'][1]:.1f} "
                              f"mm, the feature is {f.size_mm[0]} x {f.size_mm[1]} mm", f.id,
                              "cut the opening to the feature's size (the photo's look), or correct size_mm from the "
                              "photo measurement")
                    break
                if abs(off) > max(OPENING_OFFSET_MM, OPENING_SIZE_TOL * want):
                    res.error(f"feature {f.id} ({f.name}): the opening's centre is {off:+.1f} mm off the feature "
                              f"along {axis}", f.id, "centre the opening on center_mm")
                    break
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
    # 3b. Bands slide into their lug channels; they do not push in through the face or the back.
    roles = {ep.id: ep.role for ep in spec.enclosure.parts}
    for step in spec.assembly:
        if roles.get(step.part) == "strap" and step.travel_mm > 0:
            d = np.asarray(step.direction, float)
            d = d / (np.linalg.norm(d) or 1)
            if abs(float(d[2])) > 0.3:
                res.error(f"strap {step.part} is installed along {np.round(d, 2).tolist()}, through the front/back; "
                          "a band slides sideways into its lug channels", step.part,
                          "make the assembly direction the channel axis (e.g. [1, 0, 0]) and open the channel ends")
    # 3c. ... and the channel holds it: nudged 1 mm across the slide axis (either way), the band must hit the case.
    shells = [p.mesh for pid, p in parts.items() if p.kind == "enclosure" and roles.get(pid) in ("shell", "other")]
    if shells:
        case_mgr = trimesh.collision.CollisionManager()
        for i, m in enumerate(shells):
            case_mgr.add_object(f"s{i}", m)
        for step in spec.assembly:
            if roles.get(step.part) != "strap" or step.part not in parts:
                continue
            d = np.asarray(step.direction, float)
            d = d / (np.linalg.norm(d) or 1)
            band = parts[step.part].mesh
            base = case_mgr.in_collision_single(band)
            free = []
            for axis in np.eye(3):
                if abs(float(axis @ d)) > 0.7:
                    continue  # the slide axis itself is meant to be free
                for sgn in (1, -1):
                    tf = np.eye(4)
                    tf[:3, 3] = sgn * axis * 1.0
                    if not case_mgr.in_collision_single(band, transform=tf) and not base:
                        free.append((sgn * axis).tolist())
            if free:
                res.error(f"strap {step.part} is not held: it can move 1 mm along {free} without touching the case "
                          "(no lug channel around its connector bars)", step.part,
                          "cut a channel in each lug that captures the bar, open only along the slide axis")
    # 4. Hinged groups swing from closed to their use pose without running into anything.
    report["swings"] = []
    for h in mech.sweep_articulations(parts, spec):
        report["swings"].append(h.__dict__)
        res.error(f"hinge: {h.part} ({h.articulation}) hits {h.obstacle} at {h.angle_deg} deg "
                  f"(depth {h.depth_mm} mm)", h.part,
                  "check the hinge pivot/axis sign, add clearance at the hinge, or reduce open_deg")
    for art_id, h, dist in mech.hinge_offsets(parts, spec):
        if dist > 3.0:
            res.error(f"hinge: {h} is {dist:.1f} mm from the {art_id} hinge axis; the axis must run through the "
                      "hinge hardware", h, "fix pivot_mm/axis or move the hinge")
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


CABLE_MIN_DEPTH_MM = 0.8  # a cable centreline this far inside the case's convex hull is hidden behind the wall
CABLE_SHALLOW_MAX = 5  # route points allowed shallower than that (outside the ends and the hinge)
HINGE_EXEMPT_MM = 10.0


def _shallow_cable_points(ctx: Context, res: GateResult, spec, conns, c) -> tuple[int, list[float] | None]:
    parts = _scene(ctx, res, require_pcba=False)
    total, where = 0, None
    for frac in (0.0, 1.0) if spec.articulations else (0.0,):
        sc = mech.posed(parts, spec, frac) if frac else parts
        hulls = [p.mesh.convex_hull for p in sc.values()
                 if p.kind == "enclosure" and p.role in ("shell", "door", "other")]
        if not hulls:
            return 0, None
        pts = mech.resample(mech.cable_points(conns, spec, c, frac), 2.0)
        ends = np.asarray([pts[0], pts[-1]])
        keep = np.min(np.linalg.norm(pts[:, None, :] - ends[None], axis=2), axis=1) > 4.0
        for art in spec.articulations:
            o, ax = np.asarray(art.pivot_mm, float), np.asarray(art.axis, float)
            ax = ax / (np.linalg.norm(ax) or 1)
            rel = pts - o
            keep &= np.linalg.norm(rel - np.outer(rel @ ax, ax), axis=1) > HINGE_EXEMPT_MM
        if not keep.any():
            continue
        q = pts[keep]
        depth = np.max(np.stack([trimesh.proximity.signed_distance(h, q) for h in hulls]), axis=0)
        bad = depth < CABLE_MIN_DEPTH_MM
        total = max(total, int(bad.sum()))
        if bad.any() and where is None:
            where = np.round(q[bad][0], 1).tolist()
    return total, where


_CLEAR = re.compile(r"glass|lens|clear|transparent", re.I)
_SIGHT_DIRS = np.array([[x, y, z] for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1) if (x, y, z) != (0, 0, 0)],
                       float)
_SIGHT_DIRS /= np.linalg.norm(_SIGHT_DIRS, axis=1)[:, None]
CABLE_END_SKIP_MM = 3.0  # the last few mm sit in the connector, which the board hides


RAY_CHUNK = 256


def rays_any(mesh, origins, dirs, chunk: int = RAY_CHUNK) -> np.ndarray:
    """mesh.ray.intersects_any in batches. trimesh's ray-triangle search builds every candidate ray/triangle pair at
    once: 2,600 sight rays from the camera ribbon against the case, camera and CM5 meshes peaked at 12.8 GB, and two
    agents running the gate together got the build killed by systemd-oomd (camera i1, 2 Nov 23:59)."""
    o, d = np.asarray(origins, float), np.asarray(dirs, float)
    if not len(o):
        return np.zeros(0, bool)
    return np.concatenate([mesh.ray.intersects_any(o[i:i + chunk], d[i:i + chunk]) for i in range(0, len(o), chunk)])


def contains_any(mesh, pts, chunk: int = RAY_CHUNK) -> np.ndarray:
    p = np.asarray(pts, float)
    if not len(p):
        return np.zeros(0, bool)
    return np.concatenate([mesh.contains(p[i:i + chunk]) for i in range(0, len(p), chunk)])


def _visible_cable_points(parts, spec, conns) -> list[tuple[str, str, int, int, list[float]]]:
    """(cable, pose, visible, total, first visible point) for each cable seen from outside in some pose: a point is
    visible when a ray from it escapes in one of 26 directions without meeting a part (glass is see-through)."""
    out = []
    for frac in (0.0, 1.0) if spec.articulations else (0.0,):
        sc = mech.posed(parts, spec, frac) if frac else parts
        # Boards block sight too; their convex hulls are cheap to ray-test (the full PCBA meshes made this 5 min).
        occ = [p.mesh for pid, p in sc.items() if p.kind in ("enclosure", "purchased") and not _CLEAR.search(pid)]
        occ += [p.mesh.convex_hull for p in sc.values() if p.kind == "pcba"]
        if not occ:
            return out
        mesh = trimesh.util.concatenate(occ)
        for c in spec.cables:
            pts = mech.resample(mech.cable_points(conns, spec, c, frac), 2.0)
            if len(pts) < 3:
                continue
            ends = np.asarray([pts[0], pts[-1]])
            q = pts[np.min(np.linalg.norm(pts[:, None, :] - ends[None], axis=2), axis=1) > CABLE_END_SKIP_MM]
            if not len(q):
                continue
            k = len(_SIGHT_DIRS)
            o = np.repeat(q, k, axis=0) + np.tile(_SIGHT_DIRS, (len(q), 1)) * 0.6
            seen = (~rays_any(mesh, o, np.tile(_SIGHT_DIRS, (len(q), 1)))).reshape(len(q), k).any(axis=1)
            if seen.any():
                out.append((c.id, "lid open" if frac else "closed", int(seen.sum()), len(q),
                            np.round(q[seen][0], 1).tolist(), q[seen]))
    return out


def _hinge_cover_hint(spec, visible: list) -> str | None:
    """When the visible stretches sit at a hinge, say exactly what covers them: a tube on the hinge axis spanning the
    crossings (laptop i12: three lid cables crossed the open gap ~2 mm from the axis; the integration agent spent a
    45-minute turn without changing anything on a generic 'route it inside' hint)."""
    for art in spec.articulations:
        o, ax = np.asarray(art.pivot_mm, float), np.asarray(art.axis, float)
        ax = ax / (np.linalg.norm(ax) or 1)
        pts = np.vstack([v[5] for v in visible if v[1] == "closed"] or [np.zeros((0, 3))])
        if not len(pts):
            continue
        rel = pts - o
        along = rel @ ax
        radial = np.linalg.norm(rel - np.outer(along, ax), axis=1)
        near = radial < 12.0
        if near.sum() < max(3, 0.5 * len(pts)):
            continue
        a0, a1 = float(along[near].min()) - 3, float(along[near].max()) + 3
        r = float(radial[near].max())
        slim = (f"first pull the hinge waypoints to within 3 mm of the axis (now up to {r:.1f} mm), so a slim barrel "
                "covers them, then ") if r > 4.0 else ""
        return (f"the visible stretches cross the {art.id} hinge: {slim}add a hinge cover (a tube on the hinge axis "
                f"through {np.round(o, 1).tolist()} along {np.round(ax, 2).tolist()}, from {a0:.0f} to {a1:.0f} mm "
                f"along the axis, inner radius about {min(r, 3.0) + 1.0:.1f} mm, wall 0.8 mm or more), an enclosure "
                "part on the lid or the base that the cables pass through (a laptop's clutch cover), and close the "
                "base's rear opening around it; the cable enters the base right behind the cover")
    return None


def bend_radii(pts) -> list[tuple[int, float, float]]:
    """[(vertex index, turn angle in degrees, largest fillet radius that fits)] for every interior vertex of a
    polyline. A fillet at a vertex may use at most half of each neighbouring segment (so neighbouring fillets do not
    overlap): r = min(a, b) / 2 / tan(theta / 2)."""
    p = np.asarray(pts, float)
    out = []
    for i in range(1, len(p) - 1):
        u, v = p[i] - p[i - 1], p[i + 1] - p[i]
        a, b = float(np.linalg.norm(u)), float(np.linalg.norm(v))
        if a < 1e-9 or b < 1e-9:
            continue
        cos = float(np.clip(np.dot(u, v) / (a * b), -1.0, 1.0))
        theta = float(np.arccos(cos))
        if theta < np.radians(1.0):
            continue
        r = min(a, b) / 2 / max(np.tan(theta / 2), 1e-9)
        out.append((i, float(np.degrees(theta)), r))
    return out


def sideways_turns(pts, width_axis, max_deg: float = 15.0) -> list[int]:
    """Segments of a flat cable that run along its own width axis: an untwisted ribbon bends only across its width,
    so every segment stays perpendicular to the width axis it left the connector with. A sideways turn needs a
    crease (or a twist, which a short ribbon cannot take)."""
    p = np.asarray(pts, float)
    w = np.asarray(width_axis, float)
    w = w / max(np.linalg.norm(w), 1e-9)
    bad = []
    for i in range(len(p) - 1):
        d = p[i + 1] - p[i]
        n = np.linalg.norm(d)
        if n > 1e-6 and abs(float(np.dot(d / n, w))) > np.sin(np.radians(max_deg)):
            bad.append(i)
    return bad


END_ALIGN_DEG = 20.0  # a flat cable leaves a bought part's socket within this of the socket's mouth direction
UNTWISTED_DEG = 15.0  # an untwisted ribbon's width direction may differ this much between its ends
STIFF_TURN_DEG = 5.0  # a stiffened end may not turn more than this
RIBBON_OWN_END_MM = 4.0  # the last mm of a ribbon sit inside its own socket (not a collision with that part)
RIBBON_STEP_MM = 1.0
RIBBON_ACROSS = 7  # samples across a ribbon's width


def _unit(v) -> np.ndarray:
    v = np.asarray(v, float)
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-9 else v


def _arc(pts) -> np.ndarray:
    p = np.asarray(pts, float)
    return np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]


def _end_frames(spec, c, pts) -> list[tuple[np.ndarray | None, np.ndarray | None]]:
    """(width axis, mouth) at ends a and b in the world frame. A board connector's ribbon leaves parallel to the
    board, its width across the exit direction; a bought part's socket declares both (PartConnector.mouth/long_axis)."""
    out = []
    for end, p0, p1 in ((c.a, pts[0], pts[1]), (c.b, pts[-1], pts[-2])):
        if end.part.startswith("pcba"):
            d = np.asarray(p1, float) - np.asarray(p0, float)
            d[2] = 0.0
            out.append((_unit(np.cross([0.0, 0.0, 1.0], d)) if np.linalg.norm(d) > 1e-6 else None, None))
            continue
        pp = next((p for p in spec.purchased if p.id == end.part), None)
        k = next((k for k in pp.connectors if k.id == end.connector), None) if pp else None
        out.append((_unit(k.long_axis) if k and k.long_axis else None, _unit(k.mouth) if k and k.mouth else None))
    return out


def ribbon_axes(pts, keys: list[tuple[int, np.ndarray]]) -> np.ndarray:
    """The ribbon's width direction on each segment, interpolated by arc length between keyed points (ends and
    width_axis waypoints). Axes are lines: each key is flipped to agree with the one before it."""
    p = np.asarray(pts, float)
    s = _arc(p)
    ks: list[tuple[float, np.ndarray]] = []
    for i, a in sorted(keys, key=lambda t: t[0]):
        a = _unit(a)
        if ks and float(np.dot(a, ks[-1][1])) < 0:
            a = -a
        ks.append((float(s[i]), a))
    out = []
    for j in range(len(p) - 1):
        m = (s[j] + s[j + 1]) / 2
        lo = max((k for k in ks if k[0] <= m), key=lambda k: k[0], default=ks[0])
        hi = min((k for k in ks if k[0] >= m), key=lambda k: k[0], default=ks[-1])
        t = 0.0 if hi[0] - lo[0] < 1e-9 else (m - lo[0]) / (hi[0] - lo[0])
        out.append(_unit((1 - t) * lo[1] + t * hi[1]))
    return np.asarray(out)


def ribbon_problems(pts, frames, route_axes: list[tuple[int, list[float]]], stiff_end_mm: float = 0.0,
                    max_twist_deg_per_mm: float = 0.0) -> list[tuple[str, str]]:
    """How a flat cable's modelled route fails to lie like a real ribbon: [(message, fix)].
    - it enters a declared socket straight along the mouth;
    - its width direction matches each socket's long axis, changing only by a twist where one is allowed;
    - it never turns sideways in its own plane;
    - its stiffened ends run straight."""
    p = np.asarray(pts, float)
    s = _arc(p)
    out: list[tuple[str, str]] = []
    (wa, ma), (wb, mb) = frames
    for name, m, p0, p1 in (("a", ma, p[0], p[1]), ("b", mb, p[-1], p[-2])):
        if m is None:
            continue
        d = _unit(p1 - p0)
        ang = float(np.degrees(np.arccos(np.clip(np.dot(d, m), -1, 1))))
        if ang > END_ALIGN_DEG:
            out.append((f"the route leaves end {name} towards {np.round(d, 2).tolist()}, {ang:.0f} deg off the "
                        f"socket's mouth {np.round(m, 2).tolist()}; a flat cable goes straight into its socket",
                        "start the route straight out of the mouth (the first waypoint along it), or turn the part"))
    keys = ([(0, wa)] if wa is not None else []) + [(i, _unit(a)) for i, a in route_axes]
    keys += [(len(p) - 1, wb)] if wb is not None else []
    keys.sort(key=lambda t: t[0])
    for (i0, a0), (i1, a1) in zip(keys, keys[1:], strict=False):
        ang = float(np.degrees(np.arccos(min(1.0, abs(float(np.dot(a0, a1)))))))
        span = float(s[i1] - s[i0])
        if max_twist_deg_per_mm <= 0 and ang > UNTWISTED_DEG:
            out.append((f"its width runs along {np.round(a0, 2).tolist()} at route point {i0} but along "
                        f"{np.round(a1, 2).tolist()} at point {i1} ({ang:.0f} deg apart): an untwisted ribbon keeps one "
                        "width direction, so a socket is turned the wrong way for this route",
                        "turn the socket (or the part) so both long axes agree with the route, or allow a gentle "
                        "twist (max_twist_deg_per_mm) and model it with width_axis waypoints"))
            break
        if max_twist_deg_per_mm > 0 and ang > 1.0 and ang > max_twist_deg_per_mm * max(span, 1e-6):
            out.append((f"it twists {ang:.0f} deg in {span:.1f} mm between route points {i0} and {i1} (at most "
                        f"{max_twist_deg_per_mm} deg/mm)", "spread the twist over more length"))
            break
    if keys:
        axes = ribbon_axes(p, keys)
        side = [j for j in range(len(p) - 1)
                if np.linalg.norm(p[j + 1] - p[j]) > 1e-6
                and abs(float(np.dot(_unit(p[j + 1] - p[j]), axes[j]))) > np.sin(np.radians(15.0))]
        if side:
            out.append((f"{len(side)} route segments turn sideways in the ribbon's own plane (first at point "
                        f"{side[0]}); a flat cable bends only across its width",
                        "keep the route in the plane square to the ribbon's width (loops fold over, never "
                        "sideways), or rotate the connector"))
    if stiff_end_mm > 0 and len(p) > 2:
        for i, ang, _r in bend_radii(p):
            from_end = min(float(s[i]), float(s[-1] - s[i]))
            if ang > STIFF_TURN_DEG and from_end < stiff_end_mm - 1e-6:
                out.append((f"it bends {ang:.0f} deg at route point {i}, {from_end:.1f} mm from an end, inside the "
                            f"{stiff_end_mm} mm stiffened end", "run straight out of each socket for the stiffener's "
                            "length before the first bend (and leave room for that)"))
                break
    return out


def ribbon_polarity(pts, axes, ends, contacts: str = "") -> list[tuple[str, str]]:
    """Which face of the ribbon the contacts are on, and which edge pin 1 is on, carried along the route.
    ends: for a and b, (contacts face or None, pin 1 world point or None, the end's centre point). A ribbon keeps its
    width coordinate and its faces as it bends; the face normal (tangent x width) turns over through a U-turn."""
    p = np.asarray(pts, float)
    out: list[tuple[str, str]] = []
    t0, t1 = _unit(p[1] - p[0]), _unit(p[-1] - p[-2])
    m0, m1 = _unit(np.cross(t0, axes[0])), _unit(np.cross(t1, axes[-1]))
    (fa, pa, ca), (fb, pb, cb) = ends
    if contacts and fa is not None and fb is not None:
        sa, sb = np.sign(float(np.dot(m0, fa))), np.sign(float(np.dot(m1, fb)))
        if sa and sb and ((sa == sb) != (contacts == "same")):
            want = "opposite" if contacts == "same" else "same"
            out.append((f"the route brings the ribbon's {'contact' if contacts == 'same' else 'plain'} face to the "
                        f"second socket's contacts: as routed, this needs a cable with contacts on {want} sides, not "
                        f"{contacts} (the wrong type leaves every pin open, or burns out a camera)",
                        f"use a {want}-side cable, or a socket with contacts on the other side"))
    if pa is not None and pb is not None:
        ua = float(np.dot(np.asarray(pa, float) - ca, axes[0]))
        ub = float(np.dot(np.asarray(pb, float) - cb, axes[-1]))
        if abs(ua) > 0.3 and abs(ub) > 0.3 and np.sign(ua) != np.sign(ub):
            out.append(("pin 1 at one end meets the conductor that lands on the last pin at the other (mirrored "
                        "pinout: on a camera cable 3.3 V goes to ground)",
                        "turn the board socket 180 deg (or renumber its pads) so pin 1 sits on the same edge of the "
                        "ribbon as the part's pin 1"))
    return out


def _polarity_ends(conns, spec, c) -> list[tuple]:
    out = []
    for end in (c.a, c.b):
        pt, info = conns.resolve(end)
        if end.part.startswith("pcba"):
            pads = info.get("pads_world") or {}
            face = _unit(end.contacts_face) if end.contacts_face else None
            out.append((face, pads.get("1"), np.asarray(pt, float)))
        else:
            pp = next(p for p in spec.purchased if p.id == end.part)
            k = next(k for k in pp.connectors if k.id == end.connector)
            out.append((_unit(k.contacts_face) if k.contacts_face else None,
                        np.asarray(k.pin1_mm, float) if k.pin1_mm else None, np.asarray(pt, float)))
    return out


def _ribbon_lie(conns, spec, c, res: GateResult, row: dict) -> bool:
    pts = mech.cable_points(conns, spec, c, 0.0)
    if len(pts) < 2:
        return True
    frames = _end_frames(spec, c, pts)
    route_axes = [(i + 1, w.width_axis) for i, w in enumerate(c.route) if w.width_axis]
    probs = ribbon_problems(pts, frames, route_axes, c.stiff_end_mm, c.max_twist_deg_per_mm)
    keys = ([(0, frames[0][0])] if frames[0][0] is not None else []) + [(i, _unit(a)) for i, a in route_axes]
    keys += [(len(pts) - 1, frames[1][0])] if frames[1][0] is not None else []
    if keys:
        probs += ribbon_polarity(pts, ribbon_axes(pts, keys), _polarity_ends(conns, spec, c), c.contacts)
    for msg, fix in probs:
        res.error(f"cable {c.id}: {msg}", c.id, fix)
    row["ribbon_problems"] = len(probs)
    return not probs


def ribbon_samples(pts, axes, width: float, step: float = RIBBON_STEP_MM,
                   across: int = RIBBON_ACROSS) -> tuple[np.ndarray, np.ndarray]:
    """Points across a ribbon's whole width along its route, and each one's arc position (mm from end a)."""
    p = np.asarray(pts, float)
    s = _arc(p)
    half = max(width / 2 - 0.2, 0.0)
    pts_out, arc = [], []
    for j in range(len(p) - 1):
        d = p[j + 1] - p[j]
        n = max(1, int(np.ceil(np.linalg.norm(d) / step)))
        dn = _unit(d)
        a = axes[j] - np.dot(axes[j], dn) * dn  # square to the segment
        a = _unit(a) if np.linalg.norm(a) > 1e-6 else axes[j]
        for k in range(n + (1 if j == len(p) - 2 else 0)):
            c0 = p[j] + d * k / n
            for t in np.linspace(-half, half, across):
                pts_out.append(c0 + t * a)
                arc.append(s[j] + (s[j + 1] - s[j]) * k / n)
    return np.asarray(pts_out), np.asarray(arc)


def _ribbon_collision(ctx: Context, conns, spec, c, solids) -> tuple[str, list[float]] | None:
    pts = mech.cable_points(conns, spec, c, 0.0)
    frames = _end_frames(spec, c, pts)
    keys = ([(0, frames[0][0])] if frames[0][0] is not None else [])
    keys += [(i + 1, _unit(w.width_axis)) for i, w in enumerate(c.route) if w.width_axis]
    keys += [(len(pts) - 1, frames[1][0])] if frames[1][0] is not None else []
    if not keys:
        return None
    q, arc = ribbon_samples(pts, ribbon_axes(pts, keys), c.width())
    from_end = np.minimum(arc, arc[-1] - arc)
    ends = {c.a.part, c.b.part}
    for pid, mesh in solids:
        mask = from_end > (RIBBON_OWN_END_MM if pid in ends else 1.0)
        if mask.any():
            inside = contains_any(mesh, q[mask])
            if inside.any():
                return pid, np.round(q[mask][inside][0], 1).tolist()
    # The boards' own components (not the cable's own connector).
    lo, hi = q.min(axis=0) - 1.0, q.max(axis=0) + 1.0
    boards = ["pcba"] + [f"pcba:{sb.id}" for sb in spec.sub_boards]
    for part in boards:
        comps = mech.board_components_mesh(ctx.workspace, spec, part, ctx.build)
        if comps is None:
            continue
        mask = from_end > 1.0
        for end in (c.a, c.b):
            if end.part == part:
                own = mech.component_mesh(ctx.workspace, spec, part, end.connector, ctx.build)
                if own is not None:
                    b0, b1 = own.bounds[0] - 0.3, own.bounds[1] + 0.3
                    mask &= ~np.all((q >= b0) & (q <= b1), axis=1)
        if not mask.any():
            continue
        for body in comps.split(only_watertight=False):
            b0, b1 = body.bounds
            if np.any(b1 < lo) or np.any(b0 > hi):
                continue
            sel = mask & np.all((q >= b0) & (q <= b1), axis=1)
            if not sel.any():
                continue
            if body.is_watertight:
                inside = contains_any(body, q[sel])
            else:  # an open shell (many KiCad models): its box, shrunk a little
                inside = np.all((q[sel] >= b0 + 0.05) & (q[sel] <= b1 - 0.05), axis=1)
            if inside.any():
                where = q[sel][inside][0]
                return f"a component on {part} ({_nearest_ref(conns, part, where)})", np.round(where, 1).tolist()
    return None


def _nearest_ref(conns, part: str, world) -> str:
    try:
        board, tf = conns._board(part)
    except Exception:  # noqa: BLE001
        return "?"
    x0, y0 = (board.outline_bbox or (0, 0, 0, 0))[:2]
    w = np.linalg.inv(tf) @ np.r_[np.asarray(world, float), 1.0]
    best = min(board.footprints, key=lambda fp: (fp.x - x0 - w[0]) ** 2 + (-(fp.y - y0) - w[1]) ** 2, default=None)
    return f"nearest footprint {best.ref}" if best is not None else "?"


CABLE_LENGTH_TOL = 0.08  # a cable with a bend radius models its whole length: route within 8 % of it


@gate("integration.cables", "integration", "Every cable joins two real connectors and fits its route in every pose")
def cables_gate(ctx: Context, res: GateResult) -> None:
    spec = ctx.spec()
    if not spec.cables and not spec.sub_boards and not any(pp.connectors for pp in spec.purchased):
        res.info("single board, no cabled parts")
        return
    parts = _scene(ctx, res, require_pcba=False)
    conns = mech.Connectors(ctx.workspace, spec)
    used: set[tuple[str, str]] = set()
    solids = [(pid, p.mesh) for pid, p in parts.items()
              if p.kind in ("enclosure", "purchased") and p.role not in ("strap", "window") and p.mesh.is_watertight]
    shells = [p.mesh for p in parts.values() if (p.kind == "enclosure" and p.role in ("shell", "door", "window", "other"))
              or p.kind == "purchased"]
    shell = trimesh.util.concatenate(shells) if shells else None
    report = []
    for c in spec.cables:
        row = {"id": c.id}
        ok = True
        for end in (c.a, c.b):
            used.add((end.part, end.connector))
            e_pins = c.pins_b if end is c.b and c.pins_b else c.pins
            e_pitch = c.pitch_b_mm if end is c.b and c.pitch_b_mm else c.pitch_mm
            try:
                _, info = conns.resolve(end)
            except LookupError as exc:
                res.error(f"cable {c.id}: {exc}", c.id, "place that connector on the board, or fix the cable end")
                ok = False
                continue
            if end.part.startswith("pcba"):
                if info["pins"] and info["pins"] < e_pins:
                    res.error(f"cable {c.id}: {end.part} {end.connector} has {info['pins']} pads, the cable has "
                              f"{e_pins} conductors", c.id)
            else:
                if info["pins"] != e_pins:
                    res.error(f"cable {c.id}: {end.part}.{end.connector} has {info['pins']} pins, the cable "
                              f"{e_pins}", c.id)
                if c.kind in ("ffc", "fpc") and info["pitch_mm"] and abs(info["pitch_mm"] - e_pitch) > 1e-3:
                    res.error(f"cable {c.id}: pitch {e_pitch} mm does not match {end.part}.{end.connector} "
                              f"({info['pitch_mm']} mm)", c.id)
        if not ok:
            continue
        # A flat cable has the same conductor count at both ends: the two sockets must match each other, not just
        # each hold "at least" the cable (board footprints add 1-2 mounting pads).
        if c.kind in ("ffc", "fpc"):
            counts = []
            for end in (c.a, c.b):
                _, info = conns.resolve(end)
                n = info["pins"]
                counts.append((end, n, end.part.startswith("pcba")))
            want = [c.pins, c.pins_b or c.pins]
            sig = [n - (2 if board and n > w_ else 0) for (_, n, board), w_ in zip(counts, want, strict=True)]
            for (end, n, board), s_, w_ in zip(counts, sig, want, strict=True):
                if board and s_ != w_:
                    res.error(f"cable {c.id}: {end.part} {end.connector} has {n} {'pads' if board else 'pins'}; a "
                              f"{w_}-conductor {c.kind.upper()} end needs a {w_}-position connector", c.id,
                              "use the cable's pin count (and pitch) at each end")
        if c.kind == "direct":  # board-to-board / mezzanine: the two connectors mate, in every pose
            gaps = {f: mech.polyline_length(mech.cable_points(conns, spec, c, f)[[0, -1]]) for f in (0.0, 1.0)}
            if max(gaps.values()) > 3.0:
                res.error(f"cable {c.id} (direct mate): connectors are {max(gaps.values()):.1f} mm apart", c.id)
            report.append(row | {"gap_mm": round(max(gaps.values()), 2)})
            continue
        lengths = {f: mech.polyline_length(mech.cable_points(conns, spec, c, f)) for f in (0.0, 0.5, 1.0)}
        need = max(lengths.values())
        row.update(route_mm={str(k): round(v, 1) for k, v in lengths.items()}, length_mm=c.length_mm)
        if c.kind in ("ffc", "fpc"):
            for end in (c.a, c.b):
                pp = next((p for p in spec.purchased if p.id == end.part), None)
                k = next((k for k in pp.connectors if k.id == end.connector), None) if pp else None
                if k is not None and (not k.mouth or not k.long_axis):
                    res.error(f"cable {c.id}: {end.part}.{end.connector} does not say which way its socket opens "
                              "(mouth) and which way it runs (long_axis)", c.id,
                              "read both off the part's drawing and add them to the connector (world frame)")
        if c.min_bend_radius_mm:
            for f_ in sorted(lengths):
                bends = bend_radii(mech.cable_points(conns, spec, c, f_))
                sharp = [(i, a, r) for i, a, r in bends if r + 1e-6 < c.min_bend_radius_mm]
                row.setdefault("min_radius_mm", {})[str(f_)] = round(min((r for _, _, r in bends), default=1e9), 2)
                if sharp:
                    i, a, r = min(sharp, key=lambda t: t[2])
                    res.error(f"cable {c.id}: {len(sharp)} bends tighter than {c.min_bend_radius_mm} mm (worst: "
                              f"{a:.0f} deg turn at route point {i} fits only a {r:.2f} mm radius"
                              f"{'' if f_ == 0.0 else f', pose {f_}'})", c.id,
                              "model the curve with more waypoints along an arc of at least that radius, and give "
                              "it room in the case")
                    break
            if c.kind in ("ffc", "fpc"):
                ok = _ribbon_lie(conns, spec, c, res, row) and ok
            if abs(need - c.length_mm) > CABLE_LENGTH_TOL * c.length_mm:
                res.error(f"cable {c.id}: the route is {need:.1f} mm but the cable is {c.length_mm} mm; with a bend "
                          f"radius set the route must lay out the whole cable (within "
                          f"{CABLE_LENGTH_TOL:.0%}), loops included", c.id,
                          "model where the extra length lies (gentle loops in a pocket), or use the right length")
        if c.length_mm + 0.5 < need:
            res.error(f"cable {c.id}: {c.length_mm} mm is shorter than its route ({need:.1f} mm"
                      f"{' with the hinge open' if lengths[1.0] > lengths[0.0] + 0.5 else ''})",
                      c.id, "use a longer cable or route it closer to the hinge axis")
        elif c.length_mm > 1.6 * need + 10 and not c.min_bend_radius_mm:
            res.warn(f"cable {c.id}: {c.length_mm} mm for a {need:.1f} mm route leaves a lot of slack to fold away")
        # The route must run through free space, not through walls or other parts (ends excepted). A flat cable is
        # checked across its whole width (camera i1: a 16 mm ribbon was modelled as a centre line through a 5.6 mm
        # pocket), against the board's own components as well.
        pts = mech.resample(mech.cable_points(conns, spec, c, 0.0), 2.0)
        ends = np.asarray([pts[0], pts[-1]])
        far = np.min(np.linalg.norm(pts[:, None, :] - ends[None], axis=2), axis=1) > 4.0
        if c.kind in ("ffc", "fpc"):
            hit = _ribbon_collision(ctx, conns, spec, c, solids)
            if hit:
                res.error(f"cable {c.id}: the {c.width():.1f} mm wide ribbon passes through {hit[0]} near {hit[1]}",
                          c.id, "route it around (the whole width, not just its centre line), or move the part")
        else:
            for pid, mesh in solids:
                if pid in (c.a.part, c.b.part):
                    continue
                inside = contains_any(mesh, pts[far]) if far.any() else np.array([], bool)
                if inside.any():
                    q = pts[far][inside][0]
                    res.error(f"cable {c.id}: route passes through {pid} near {np.round(q, 1).tolist()}", c.id,
                              "add waypoints that go around it")
                    break
        # ... and stay inside the product: from inside, a ray in every axis direction hits the case. A cable that
        # runs along the outside of a bezel or deck has at least one open side.
        if shell is not None and far.any():
            inner = pts[far]
            # Inside = blocked both ways along at least two of the three axes (one axis may escape through a port
            # opening or a keyboard well).
            closed_axes = np.zeros(len(inner), int)
            for k in range(3):
                both = np.ones(len(inner), bool)
                for sgn in (1, -1):
                    dvec = np.zeros(3)
                    dvec[k] = sgn
                    both &= rays_any(shell, inner, np.repeat(dvec[None], len(inner), axis=0))
                closed_axes += both.astype(int)
            out = inner[closed_axes < 2]
            if len(out) > max(2, 0.1 * len(inner)):
                res.error(f"cable {c.id}: {len(out)} of {len(inner)} route points are outside the case (e.g. near "
                          f"{np.round(out[0], 1).tolist()}); route it inside the enclosure", c.id)
        # ... and deep enough inside to be hidden, in the closed and the open pose: laptop i11's webcam FPC ran along
        # the outside edge of the lid (250 of 252 points under 0.8 mm deep, up to 1.4 mm outside) and passed the
        # axis test above. Points near the ends and the hinge axis (where cables pass between halves) are exempt.
        shallow_total, where = _shallow_cable_points(ctx, res, spec, conns, c)
        if shallow_total > CABLE_SHALLOW_MAX:
            res.error(f"cable {c.id}: {shallow_total} route points are within {CABLE_MIN_DEPTH_MM} mm of the outside "
                      f"of the case (e.g. near {where}), so it shows through or runs on the outside", c.id,
                      "route it through the cavity behind the panel/bezel, with waypoints at least 1 mm in from the "
                      "outer surface")
        row["shallow_points"] = shallow_total
        report.append(row)
    # Line of sight: a cable you can see from outside in any pose is not hidden, however deep it sits in a hull.
    # Laptop i12 passed the depth rule while its display FFC, backlight harness and webcam flex crossed the open
    # hinge gap (exempt from the depth rule) and the webcam flex ran along the lid's hinge edge outside the shell.
    visible = _visible_cable_points(parts, spec, conns)
    cover = _hinge_cover_hint(spec, visible)
    for cid, pose, n, total, where, _pts in visible:
        res.error(f"cable {cid}: {n} of {total} points can be seen from outside the product ({pose}; e.g. at {where}): "
                  "it runs through a gap or along an outer edge", cid,
                  cover or ("route it inside the casing; through a hinge, run it inside the hinge barrel or a covered "
                            "channel (a thinner cable such as a micro-coax harness fits where a 0.5 mm FFC does not), "
                            "and give the route waypoints that stay behind the shell, bezel or hinge cover"))
    # Everything that needs a cable has one.
    for pp in spec.purchased:
        for k in pp.connectors:
            if (pp.id, k.id) not in used:
                res.error(f"{pp.id}.{k.id} ({k.kind or 'connector'}) is not connected by any cable", pp.id,
                          "add a cables[] entry to the board connector it plugs into")
    cabled = {e.part for c in spec.cables for e in (c.a, c.b)}
    for sb in spec.sub_boards:
        if f"pcba:{sb.id}" not in cabled:
            res.error(f"board {sb.id} is not connected to anything (no cable ends on pcba:{sb.id})", sb.id)
    res.metrics.update(cables=len(spec.cables))
    res.evidence.append(str(ctx.build.relative_to(ctx.workspace) / "cables.json"))
    (ctx.build / "cables.json").write_text(json.dumps(report, indent=1))


@gate("integration.actuators", "integration", "Every button, crown, dial or sensor window physically works its part")
def actuators_gate(ctx: Context, res: GateResult) -> None:
    spec = ctx.spec()
    if not spec.actuators:
        if any(f.kind in ("button", "switch") and f.implement not in ("none", "case") for f in spec.fidelity.must_match):
            res.error("buttons/switches in the spec but no `actuators` entries")
        else:
            res.info("no actuators in this product")
        return
    parts = _scene(ctx, res, require_pcba=False)
    report = []
    used: dict[str, set[int]] = {}
    for a in spec.actuators:
        r = mech.check_actuator(ctx.workspace, spec, parts, a, ctx.build)
        report.append(r.__dict__)
        res.metrics[a.id] = r.metrics
        for p in r.problems:
            res.error(f"actuator {a.id} ({a.kind}): {p}", a.id)
        if r.body_index is not None:
            used.setdefault(a.case_part, set()).add(r.body_index)
    # Every separate piece of a control part must be the piece that works some switch. Desktop i15's brightness
    # wheel was two cylinders 48 mm apart: the hidden one sat on the trimmer (and passed), the one at the opening
    # turned nothing.
    for pid, idx in used.items():
        bodies = parts[pid].bodies or [parts[pid].mesh]
        for i, b in enumerate(bodies):
            if i not in idx and len(b.faces) >= 4:
                res.error(f"{pid}: a separate piece at {np.round(b.centroid, 1).tolist()} ({b.volume:.0f} mm^3) is not "
                          "connected to the piece that works its switch, so it moves nothing: make the control one "
                          "solid from the opening to the switch (or put that piece in its own part)", pid)
    (ctx.build / "actuators.json").write_text(json.dumps(report, indent=1, default=float))
    res.evidence.append(str((ctx.build / "actuators.json").relative_to(ctx.workspace)))


PORT_REACH_MM = 4.0  # a plug reaches ~wall + recess; USB-C plugs tolerate about 1-2 mm of recess plus the wall


@gate("integration.ports", "integration", "Every port opening has its connector right behind it (a plug can mate)")
def ports_gate(ctx: Context, res: GateResult) -> None:
    spec = ctx.spec()
    tested = 0
    boards = [("pcba", spec.board)] + [(f"pcba:{sb.id}", sb) for sb in spec.sub_boards]
    for f in spec.fidelity.must_match:
        takes_something = f.kind in ("port", "slot", "card", "card_slot") or (
            "pcb" in f.implement and f.kind not in ("button", "switch", "led", "display", "sensor")
            and any(w in f.name.lower() for w in ("slot", "socket", "card", "jack", "port")))
        if not takes_something or f.view not in mech.VIEW_AXES or f.center_mm is None or f.implement == "none":
            continue
        refs = [(pid, pl.ref) for pid, bs in boards for pl in bs.placement if getattr(pl, "feature", None) == f.id]
        if not refs:
            if "pcb" in f.implement:
                res.error(f"port {f.id} ({f.name}) has no connector in any board.placement (feature: {f.id})", f.id)
            continue
        origin, _ = mech.feature_ray(spec, f, 0.0)
        probe = trimesh.creation.icosphere(subdivisions=1, radius=0.1)
        probe.apply_translation(origin)
        # A feature tags its receptacle and often supporting parts too (the FFC to its daughter board, a VBUS
        # switch): the port works if the closest tagged connector is at the opening (laptop i7 v35 false positive).
        reach: list[tuple[float, str, str]] = []
        for pid, ref in refs:
            mesh = mech.component_mesh(ctx.workspace, spec, pid, ref, ctx.build)
            if mesh is None:
                continue
            reach.append((float(mech._manager("c", mesh).min_distance_single(probe)), pid, ref))
        if not reach:
            res.warn(f"port {f.id}: no 3D model for {', '.join(r for _, r in refs)}; reach not checked")
            continue
        tested += 1
        d, pid, ref = min(reach)
        res.metrics[f.id] = {"ref": f"{pid}/{ref}", "reach_mm": round(d, 1),
                             "also_tagged": [f"{p}/{r}" for _, p, r in sorted(reach)[1:]]}
        conn = mech.component_mesh(ctx.workspace, spec, pid, ref, ctx.build)
        mouth, _ = mech.mouth_direction(conn, _into_board(spec, pid, ref)) if conn is not None else (None, None)
        if mouth is not None:
            enclosure = [p.mesh for p in _scene(ctx, res, require_pcba=False).values()
                         if p.kind == "enclosure" and p.role not in ("strap", "band", "button", "window")]
            pp = mech.plug_path(conn, mouth, enclosure)
            res.metrics[f.id]["plug_path_blocked"] = f"{pp['blocked']}/{pp['total']}"
            if pp["blocked"]:
                res.error(f"port {f.id} ({f.name}): {pp['blocked']} of {pp['total']} rays from {ref}'s mouth hit the "
                          f"case within {mech.PLUG_PATH_MM:g} mm: the opening is off the connector (blocked side "
                          f"at {pp['offset']} mm from the mouth centre) or too small for the plug", f.id,
                          "centre the opening on the connector's mouth as its 3D model places it, with clearance "
                          "for the plug's overmold")
        if d > PORT_REACH_MM:
            fix = "put the connector at the wall (move the board, or put the port on a daughter board there)"
            if f.view in ("left", "right") and conn is not None:
                o2, _ = mech.feature_ray(spec, f, 0.0, swap_uv=True)
                probe2 = trimesh.creation.icosphere(subdivisions=1, radius=0.1)
                probe2.apply_translation(o2)
                d2 = float(mech._manager("c", conn).min_distance_single(probe2))
                if d2 <= PORT_REACH_MM:
                    fix = (f"the feature's center_mm looks swapped: read as [{f.center_mm[1]:g}, {f.center_mm[0]:g}] "
                           f"the connector is {d2:.1f} mm from the opening. Side views use u = distance down from "
                           "the top edge and v = distance in from the front face; fix center_mm/size_mm in the "
                           "spec (all left/right features), not the board")
            res.error(f"port {f.id} ({f.name}): the nearest connector ({ref}) is {d:.1f} mm behind the opening; a "
                      f"plug cannot reach it (max {PORT_REACH_MM} mm)", f.id, fix)
    res.metrics["ports_tested"] = tested


CABLE_CONNECTOR_KINDS = ("ffc", "fpc", "harness")
CABLE_EDGE_MM = 3.0  # a cable connector sits within this of a board edge (owner rule)
VERTICAL_CLEAR_MM = 10.0
SCREW_SUPPORT_MM = 1.0  # case material this close to the board around a hole holds it


def _into_board(spec, pid: str, ref: str) -> np.ndarray:
    """World direction from a placed part into its own board (down for a top-side part on a flat main board)."""
    bs = spec.board if pid == "pcba" else next((b for b in spec.sub_boards if f"pcba:{b.id}" == pid), spec.board)
    tf = np.eye(4) if bs is spec.board else mech.board_transform(bs)
    n = tf[:3, :3] @ np.array([0.0, 0, 1])
    side = next((getattr(pl, "side", "top") for pl in bs.placement if pl.ref == ref), "top")
    return -n if side != "bottom" else n


def port_facing(ctx: Context, res: GateResult, board: str | None = None) -> int:
    """Each user-facing port's connector, on its 3D model, opens towards its case opening. Needs only the spec and
    the board, so it also runs in the board stage (board.port_facing). Returns how many ports were checked."""
    spec = ctx.spec()
    boards = [("pcba", spec.board)] + [(f"pcba:{sb.id}", sb) for sb in spec.sub_boards]
    if board:
        boards = [(pid, b) for pid, b in boards if (pid == "pcba" and board == "main") or pid == f"pcba:{board}"]
    checked = 0
    for f in spec.fidelity.must_match:
        takes = f.kind in ("port", "slot", "card", "card_slot") or (
            "pcb" in f.implement and f.kind not in ("button", "switch", "led", "display", "sensor")
            and any(w in f.name.lower() for w in ("slot", "socket", "card", "jack", "port")))
        flat = any(w in f.name.lower() for w in ("contact", "pogo", "pad", "magnetic", "spring"))
        if not takes or flat or f.view not in mech.VIEW_AXES or f.implement == "none":
            continue  # charging contacts and pogo pads have no mouth
        origin, inward = mech.feature_ray(spec, f, 0.0)
        inward = np.asarray(inward, float)
        refs = [(pid, pl.ref) for pid, bs in boards for pl in bs.placement if getattr(pl, "feature", None) == f.id]
        near = []
        for pid, ref in refs:
            m = mech.component_mesh(ctx.workspace, spec, pid, ref, ctx.build)
            if m is not None:
                near.append((float(np.linalg.norm(m.centroid - np.asarray(origin))), pid, ref, m))
        if not near:
            continue
        _, pid, ref, mesh = min(near, key=lambda x: x[0])
        checked += 1
        mouth, scores = mech.mouth_direction(mesh, _into_board(spec, pid, ref))
        res.metrics[f.id] = {"ref": f"{pid}/{ref}", "cavity_by_ray": {str(k): round(v, 2) for k, v in scores.items()}}
        if mouth is None:
            res.error(f"port {f.id} ({f.name}): the 3D model of {ref} shows no mouth on any side, so which way it "
                      "faces cannot be checked", f.id,
                      "use the manufacturer's 3D model of the connector (with its opening modelled)")
            continue
        facing = float(mouth @ -inward)
        res.metrics[f.id]["facing"] = round(facing, 2)
        if facing < 0.9:
            bs = next((b for p2, b in boards if p2 == pid), spec.board)
            tf = np.eye(4) if bs is spec.board else mech.board_transform(bs)
            normal = tf[:3, :3] @ np.array([0.0, 0, 1])
            if abs(float(normal @ -inward)) > 0.9:
                fix = (f"the opening faces straight out of this board's face, so no rotation of a right-angle part "
                       f"can work: use a vertical (top-entry) receptacle for {ref}, or put the port on a small "
                       "daughter board standing at that wall")
            else:
                fix = (f"rotate {ref} on its board so its mouth points out through the opening (often 180 deg), "
                       "and keep it at the board edge")
            res.error(f"port {f.id} ({f.name}): {ref}'s mouth faces {np.round(mouth, 2).tolist()}, but the case "
                      f"opening is towards {np.round(-inward, 2).tolist()}; a plug cannot enter", f.id, fix)
    return checked


def _known_mouth(ctx: Context, spec, part: str, ref: str):
    """A side-entry connector's mouth in its board's frame (x right, y up, as the board meshes are), from its family
    and pads; None for vertical or unknown parts."""
    from .. import connectors as C
    from .. import kicad
    from .. import sexpr as sx

    bid = "main" if part == "pcba" else part.split(":", 1)[1]
    try:
        proj = kicad.find_projects(ctx.workspace, spec.product.slug, [b.id for b in spec.sub_boards]).get(bid)
    except kicad.KiCadError:
        return None
    if proj is None:
        return None
    bs = spec.board if bid == "main" else next((b for b in spec.sub_boards if b.id == bid), None)
    declared = {pl.ref: pl.mates for pl in (bs.placement if bs else []) if getattr(pl, "mates", None)}
    for fp in sx.children(sx.load(proj.pcb), "footprint"):
        if C._fp_text(fp)[0] == ref:
            m, _ = C.resolve(fp, declared)
            if m is None or m.mouth_board is None:
                return None
            return np.array([m.mouth_board[0], -m.mouth_board[1], 0.0])
    return None


@gate("integration.mating", "integration",
      "Every connector faces what mates with it, and every mounting hole sits on a boss (checked on the 3D models)")
def mating_gate(ctx: Context, res: GateResult) -> None:
    """Direction, not just proximity (laptop i7: both USB-C mouths faced into their daughter board and passed
    integration.ports, which only measured distance). Ports: the model's mouth faces the case opening. FFC/FPC
    cable ends: the mouth faces the cable's route. Mounting holes: case material supports the board there."""
    spec = ctx.spec()
    boards = [("pcba", spec.board)] + [(f"pcba:{sb.id}", sb) for sb in spec.sub_boards]
    checked = port_facing(ctx, res)
    # Cable connectors (FFC/FPC and wire-to-board): at a board edge, facing out over it, nothing in between
    # (owner rule, 2026-10-27: a laptop FFC sat mid-board facing inward behind other parts). Vertical/top-entry
    # connectors may sit anywhere with nothing above them.
    comps: dict[str, trimesh.Trimesh | None] = {}
    seen: set[tuple[str, str]] = set()
    for c in spec.cables:
        if c.kind not in CABLE_CONNECTOR_KINDS:
            continue
        for end in (c.a, c.b):
            key = (end.part, end.connector)
            if not end.part.startswith("pcba") or not end.connector or key in seen:
                continue
            seen.add(key)
            m = mech.component_mesh(ctx.workspace, spec, end.part, end.connector, ctx.build)
            if m is None:
                continue
            bs = next((b for p2, b in boards if p2 == end.part), None)
            if bs is None:
                continue
            tf = np.eye(4) if bs is spec.board else mech.board_transform(bs)
            inv = np.linalg.inv(tf)
            local = m.copy()
            local.apply_transform(inv)
            (x0, y0, z0), (x1, y1, z1) = local.bounds
            W, H, T = bs.width_mm, bs.height_mm, float(spec.fab.thickness_mm or 1.6)
            top = (z0 + z1) / 2 > T / 2
            known = _known_mouth(ctx, spec, end.part, end.connector)
            if known is not None:
                # The connector's family and pads say which way it mates (connectors.py); the mesh probe read the
                # open back of laptop i12's JST PH housings as their mouth.
                mouth, sure = known, True
            else:
                mouth, scores = mech.mouth_direction(local)
                sure = mouth is not None and mech.mouth_confident(scores)
            checked += 1
            where = f"cable {c.id}: {end.connector} on {end.part}"
            if end.part not in comps:
                cm = mech.board_components_mesh(ctx.workspace, spec, end.part, ctx.build)
                if cm is not None:
                    cm.apply_transform(inv)
                comps[end.part] = cm
            others = comps[end.part]
            if sure and abs(float(mouth[2])) > 0.7:  # vertical: the cable comes straight off the board
                if others is not None:
                    zs = z1 + 0.3 if top else z0 - 0.3
                    up = np.array([0.0, 0, 1 if top else -1])
                    pts = np.array([[x, y, zs] for x in np.linspace(x0, x1, 7) for y in np.linspace(y0, y1, 5)])
                    loc, ri, _ = others.ray.intersects_location(pts, np.tile(up, (len(pts), 1)),
                                                                multiple_hits=False)
                    if len(ri) and float(np.min(np.linalg.norm(loc - pts[ri], axis=1))) < VERTICAL_CLEAR_MM:
                        res.error(f"{where}: a vertical connector needs {VERTICAL_CLEAR_MM:.0f} mm clear above it "
                                  "for the cable; a part sits over it", c.id)
                continue
            # A cable to a part mounted on this same board (a camera on standoffs above it) does not leave the
            # board: its socket faces the cable's route instead of an edge (owner, 3 Nov), and integration.cables
            # checks the full-width path from mouth to mouth.
            other = c.b if end is c.a else c.a
            op = next((p for p in spec.purchased if p.id == other.part), None)
            if op is not None and op.connects_to == end.part:
                pts = mech.cable_points(mech.Connectors(ctx.workspace, spec), spec, c, 0.0)
                if end is c.b:
                    pts = pts[::-1]
                d = inv[:3, :3] @ (np.asarray(pts[1], float) - np.asarray(pts[0], float))
                d[2] = 0.0
                res.metrics[f"{c.id}:{end.connector}"] = {"edge": "on-board part", "mouth_sure": sure}
                if sure and np.linalg.norm(d) > 1e-6 and float(mouth @ (d / np.linalg.norm(d))) < 0.7:
                    res.error(f"{where} opens towards {np.round(mouth, 2).tolist()}, but its cable's route leaves "
                              f"towards {np.round(d / np.linalg.norm(d), 2).tolist()}", c.id,
                              f"rotate {end.connector} so it opens along the route, or start the route out of its "
                              "mouth")
                elif not sure:
                    res.warn(f"{where}: its model does not show which way it opens; check it faces its route")
                continue
            edges = {"left": (x0, np.array([-1.0, 0, 0])), "right": (W - x1, np.array([1.0, 0, 0])),
                     "top": (-y1, np.array([0.0, 1, 0])), "bottom": (H + y0, np.array([0.0, -1, 0]))}
            name, (dist, out_dir) = min(edges.items(), key=lambda kv: kv[1][0])
            res.metrics[f"{c.id}:{end.connector}"] = {"edge": name, "edge_mm": round(float(dist), 1),
                                                      "mouth_sure": sure}
            if dist > CABLE_EDGE_MM:
                res.error(f"{where} is {dist:.1f} mm from the nearest board edge ({name}); a cable connector sits "
                          f"at the edge (within {CABLE_EDGE_MM:.0f} mm), facing out", c.id,
                          f"move {end.connector} to the {name} edge with its opening facing outward, or use a "
                          "vertical (top-entry) connector with nothing above it")
            if sure and float(mouth @ out_dir) < 0.7:
                res.error(f"{where} opens towards {np.round(mouth, 2).tolist()}, not out over the {name} edge "
                          f"{out_dir.tolist()}", c.id, f"rotate {end.connector} so its opening faces the edge")
            elif not sure:
                res.warn(f"{where}: its model does not show which way it opens; check it faces the {name} edge "
                         "(render-ports / the PCB chapter)")
            if others is not None and dist > 0.2:
                # nothing on the board between the connector and its edge
                a = np.array([0.0, 1, 0]) if abs(out_dir[0]) > 0 else np.array([1.0, 0, 0])
                span = (y0, y1) if a[1] else (x0, x1)
                face = {"left": x0, "right": x1, "top": y1, "bottom": y0}[name]
                zs = (z0 + z1) / 2
                pts = []
                for q in np.linspace(span[0] + 0.3, span[1] - 0.3, 7):
                    pt = np.array([face, q, zs]) if a[1] else np.array([q, face, zs])
                    pts.append(pt + out_dir * 0.15)
                pts = np.array(pts)
                loc, ri, _ = others.ray.intersects_location(pts, np.tile(out_dir, (len(pts), 1)), multiple_hits=False)
                if len(ri) and float(np.min(np.linalg.norm(loc - pts[ri], axis=1))) < dist - 0.2:
                    res.error(f"{where}: other parts sit between it and the {name} edge; the cable cannot get in",
                              c.id, "clear the strip between the connector and the board edge")
    scene, _ = mech.load_scene(ctx.workspace, spec, ctx.build)
    case = [p.mesh for p in scene.values() if p.kind == "enclosure" and p.role not in ("strap", "window")]
    queries = [trimesh.proximity.ProximityQuery(m) for m in case]
    for pid, bs in boards:
        for hole in bs.mounting_holes:
            top, n = mech.hole_world(spec, bs, hole)
            bottom = top - n * float(spec.fab.thickness_mm or 1.6)
            u = np.cross(n, [0.0, 0, 1]) if abs(n[2]) < 0.9 else np.cross(n, [1.0, 0, 0])
            u /= np.linalg.norm(u)
            v = np.cross(n, u)
            r = hole.drill_mm / 2 + 1.0  # the boss face under the screw head / around the hole
            ring = [r * (np.cos(a) * u + np.sin(a) * v) for a in np.linspace(0, 2 * np.pi, 12, endpoint=False)]
            held, pilot_blocked = False, False
            for face, out in ((bottom, -n), (top, n)):
                pts = np.array([face + out * 0.3 + d for d in ring])
                inside = max(int((q.signed_distance(pts) > 0).sum()) for q in queries) if queries else 0
                if inside >= 4:
                    held = True
                    centre = np.array([face + out * 0.3])
                    pilot_blocked = any(float(q.signed_distance(centre)[0]) > 0 for q in queries)
                    break
            checked += 1
            where = f"{pid} mounting hole at ({hole.x_mm}, {hole.y_mm})"
            if not held:
                res.error(f"{where}: no case boss within {SCREW_SUPPORT_MM} mm of the board around it; a screw "
                          "there holds nothing", pid, "add a boss/standoff in the case under each mounting hole "
                          "(cad.standoff), with a pilot hole for the screw")
            elif pilot_blocked:
                res.warn(f"{where}: the boss under it is solid on the hole's axis (no pilot hole for the screw)")
    res.metrics["checked"] = checked


CHARGER_MIN_FILL = 0.2  # a slide-on charger is a solid battery pack (band i7's was a 0.04 % solid wire frame)
CHARGER_TOUCH_MM = 0.2  # the charger's pins touch the contacts (0.5 let a 0.32 mm gap through)


@gate("integration.band", "integration",
      "A wrist band closes round the wrist, its sensor faces the wrist, and a slide-on charger meets its contacts")
def band_gate(ctx: Context, res: GateResult) -> None:
    """Owner feedback on smart band i6 (no loop, no frame, invented port). Geometry, on the real meshes: the band
    is one closed loop; round a wrist of the modelled size it neither cuts in nor stands off; the sensor window
    faces into the loop; the charger touches the puck's charging contacts."""
    spec = ctx.spec()
    b = spec.band
    if b is None:
        raise NotApplicable("not a wrist band")
    parts, _ = mech.load_scene(ctx.workspace, spec, ctx.build)
    band = parts.get(b.band_part)
    if band is None:
        res.error(f"band part {b.band_part} has no mesh")
        return
    for msg, where in mech.check_band(spec, parts, res.metrics):
        res.error(msg, where)
    if b.charger and b.charger not in {pp.id for pp in spec.purchased}:
        # Band i7 pointed band.charger at a 4 x 5 mm printed "pogo clip" beside the contacts while the bought
        # charger floated 5.6 mm away: the check measured a proxy. The charger is the bought accessory.
        res.error(f"band.charger '{b.charger}' is not a purchased part: the charger is the bought accessory "
                  "(its model under `purchased`), and that part must reach the contacts, not a printed stand-in",
                  b.charger)
    if b.charger and b.charger in parts:
        cm = parts[b.charger].mesh
        fill = abs(float(cm.volume)) / max(float(np.prod(cm.extents)), 1e-9)
        res.metrics["charger_fill"] = round(fill, 3)
        if fill < CHARGER_MIN_FILL:
            # Band i7 cut its bought charger down to a 4.8 x 1.45 mm rim clip and sub-mm wires (1.8 mm^3 in a
            # 24 x 22 x 8 mm box) so it could reach the contacts; the judge saw it, the gate did not.
            res.error(f"the charger {b.charger} is {100 * fill:.1f}% solid inside its {np.round(cm.extents, 1).tolist()} "
                      "mm box: model the real accessory's body (a battery pack), not a frame or wires", b.charger)
    if b.charger and b.charger_contacts:
        charger = parts.get(b.charger)
        pads = mech.component_mesh(ctx.workspace, spec, "pcba", b.charger_contacts, ctx.build)
        if charger is None or pads is None:
            res.error(f"charger {b.charger} or contacts {b.charger_contacts} has no mesh", b.charger)
        else:
            d = float(mech._manager("c", charger.mesh).min_distance_single(pads))
            res.metrics["charger_contact_gap_mm"] = round(d, 2)
            if d > CHARGER_TOUCH_MM:
                res.error(f"the slid-on charger {b.charger} stops {d:.1f} mm from the charging contacts "
                          f"{b.charger_contacts}; its pins must touch them", b.charger)


@gate("integration.retention", "integration",
      "Every assembled part is held in place by something real (snap, clip, screw, adhesive, press fit, captured)")
def retention_gate(ctx: Context, res: GateResult) -> None:
    """Owner feedback (watch i9): buttons slid into their holes after the case closed, held by nothing. Each step
    declares `held_by`; the meshes must show it (a barb that catches, a part that blocks, a ledge to bond to)."""
    spec = ctx.spec()
    parts, _ = mech.load_scene(ctx.workspace, spec, ctx.build)
    for msg, where in mech.check_retention(spec, parts, res.metrics):
        res.error(msg, where, "choose how it is held and model it: snap fingers with a barb behind the wall, a "
                              "bought clip/screw, a bonded ledge, or a later part that traps it")


@gate("fidelity.dims", "mechanical", "Key proportions (bezel, edge and centre thickness, overall size) match the reference")
def dims_gate(ctx: Context, res: GateResult) -> None:
    """Measured on the assembled meshes against `fidelity.dimensions` (from the published spec or the photos)."""
    spec = ctx.spec()
    if not spec.fidelity.dimensions:
        res.warn("no key dimensions in fidelity.dimensions: bezel and profile are not checked against the reference")
        return
    parts, _ = mech.load_scene(ctx.workspace, spec, ctx.build)
    got = mech.measure_key_dims(spec, parts)
    res.metrics.update({k: round(v, 2) for k, v in got.items()})
    want_r = spec.envelope.corner_radius_mm
    if want_r and "corner_radius" in got and not any(kd.kind == "corner_radius" for kd in spec.fidelity.dimensions):
        if abs(got["corner_radius"] - want_r) > max(1.0, 0.15 * want_r):
            res.error(f"corner radius: {got['corner_radius']:.1f} mm built, envelope.corner_radius_mm is {want_r} mm "
                      "(tablet i1: 14 mm specified, cut to 5.2 mm so a board corner fitted)", "corner_radius",
                      "build the specified corners; make room inside instead (clip or radius the board corner)")
    for kd in spec.fidelity.dimensions:
        have = got.get(kd.kind)
        if have is None:
            res.warn(f"{kd.name}: could not measure {kd.kind} (no front window / no body under the ray)")
            continue
        if abs(have - kd.value_mm) > kd.tol_mm:
            res.error(f"{kd.name}: {have:.1f} mm, the reference is {kd.value_mm} mm (+/-{kd.tol_mm}; {kd.source})",
                      kd.kind, "reshape the case to the reference's proportions")


# Radio parts with an antenna on the part itself (module PCB antenna or a chip antenna). "U"/"IPEX" variants use an
# external antenna and are skipped.
_ANTENNA_PARTS = ("WROOM", "MINI-1", "ESP32-C3-MINI", "ESP32-S3-MINI", "NRF52", "NINA-B", "BGM", "MGM", "ANT", "CHIP ANTENNA")
_EXTERNAL_ANT = ("WROOM-02U", "WROOM-32U", "MINI-1U", "IPEX", "-U-", "WROOM-1U")
# Bought compute/radio modules with an antenna on the module.
_MODULE_RADIOS = ("CM5", "COMPUTE MODULE 5", "CM4", "COMPUTE MODULE 4", "RASPBERRY PI ZERO", "PICO W", "ESP32")
_METALS = ("alumin", "steel", "titanium", "brass", "copper", "zinc", "magnesium", "stainless")


_RF_OPAQUE = re.compile(r"display|\blcd\b|oled|\bpanel\b|batter|li-?po|li-?ion|pouch|shield", re.I)


def _is_metal(ep, default_process: str) -> bool:
    mat = (ep.material or "").lower()
    if mat:
        return any(m in mat for m in _METALS)
    return (ep.process or default_process) in ("cnc", "sheet_metal")  # default materials are aluminium


@gate("integration.rf", "integration", "A radio's antenna is not sealed inside metal (an RF window exists)")
def rf_gate(ctx: Context, res: GateResult) -> None:
    spec = ctx.spec()
    from .. import kicad

    # What is really on the boards (the agent may have changed a part since the spec was locked), plus bought modules.
    on_board: list[tuple[str, str, str]] = []  # (scene part, ref, part number text)
    try:
        projects = kicad.find_projects(ctx.workspace, spec.product.slug, [b.id for b in spec.sub_boards])
    except kicad.KiCadError:
        projects = {}
    for bid, proj in projects.items():
        try:
            board = kicad.load_board(proj.pcb)
        except Exception:  # noqa: BLE001
            continue
        for fp in board.footprints:
            text = " ".join([fp.value, fp.lib_id] + [v for k, v in fp.fields.items() if k.upper() in ("MPN", "LCSC", "PART")])
            on_board.append(("pcba" if bid == "main" else f"pcba:{bid}", fp.ref, text.upper()))
    radios, external = [], []
    for pid, ref, text in on_board:
        if any(k in text for k in _ANTENNA_PARTS):
            (external if any(k in text for k in _EXTERNAL_ANT) else radios).append((pid, ref, text[:40]))
    for pp in spec.purchased:
        text = f"{pp.mpn} {pp.description}".upper()
        if any(k in text for k in _MODULE_RADIOS):
            radios.append((pp.id, "", text[:40]))
    # An external-antenna module needs an antenna somewhere (a u.FL/IPEX lead to a bought antenna, or a chip antenna).
    has_antenna = any(("ANT" in t and "WROOM" not in t) or "U.FL" in t or "IPEX" in t for _, _, t in on_board) or any(
        "antenna" in f"{pp.description} {pp.mpn}".lower() for pp in spec.purchased)
    for _pid, ref, text in external:
        if not has_antenna:
            res.error(f"{ref} ({text.strip()}) is an external-antenna radio module but there is no antenna (connector + "
                      "bought antenna, or a chip antenna): it will barely work", ref)
    if not radios:
        res.info("no on-part antennas on the boards or in bought modules")
        return
    parts = _scene(ctx, res, require_pcba=False)
    metal = [parts[ep.id].mesh for ep in spec.enclosure.parts
             if ep.id in parts and ep.role not in ("strap",) and _is_metal(ep, spec.enclosure.process)]
    other = [parts[ep.id].mesh for ep in spec.enclosure.parts
             if ep.id in parts and ep.role not in ("strap",) and not _is_metal(ep, spec.enclosure.process)]
    if not metal:
        res.info("no metal enclosure parts")
        return
    # Bought parts that block RF like metal: a display module's metal back frame, a battery's foil pouch, a shield
    # can. Tablet i2's antenna "radiated" only through the front, i.e. through its LCD module; the plastic window it
    # had in the top edge sat 20 mm to one side and 24 mm above the antenna.
    metal += [parts[pp.id].mesh for pp in spec.purchased
              if pp.id in parts and _RF_OPAQUE.search(f"{pp.id} {pp.description}")]
    metal_m = trimesh.util.concatenate(metal)
    other_m = trimesh.util.concatenate(other) if other else None
    for pid, ref, mpn in radios:
        if ref:
            mesh = mech.component_mesh(ctx.workspace, spec, pid, ref, ctx.build)
        else:
            mesh = parts[pid].mesh if pid in parts else None
            ref = pid
        if mesh is None:
            res.warn(f"{ref} ({mpn}): no 3D model; RF enclosure not checked")
            continue
        c = mesh.centroid
        open_dirs = []
        for d in ([1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]):
            o, v = c.reshape(1, 3), np.asarray([d], float)
            hm = metal_m.ray.intersects_location(o, v)[0]
            dm = float(np.min(np.linalg.norm(hm - c, axis=1))) if len(hm) else np.inf
            dn = np.inf
            if other_m is not None:
                hn = other_m.ray.intersects_location(o, v)[0]
                dn = float(np.min(np.linalg.norm(hn - c, axis=1))) if len(hn) else np.inf
            if dn < dm or dm == np.inf:  # a non-metal part (window, back) or open air comes first
                open_dirs.append(d)
        res.metrics[ref] = {"mpn": mpn, "rf_open_directions": open_dirs}
        if not open_dirs:
            res.error(f"{ref} ({mpn}) antenna is sealed inside metal on every side; give it an RF-transparent window "
                      "(ceramic/sapphire/plastic back or an antenna slot) or use an external-antenna variant", ref)


@gate("board.port_facing", "electrical", "Every user-facing port's connector opens towards its case opening (3D model)")
def port_facing_gate(ctx: Context, res: GateResult) -> None:
    """The port half of integration.mating, run while the board is designed. Desktop i15 and i17 both learnt only at
    integration, 9 h in, that their rear USB-C receptacles opened downwards: the CM5 board stood parallel to the
    rear wall with horizontal receptacles. It needs no case: the board, its placement and the wall are in the spec."""
    if not port_facing(ctx, res, ctx.board_filter):
        raise NotApplicable("no user-facing port connectors on this board")


BATTERY_MIN_FILL = 0.70
BATTERY_FILL_MIN_CAVITY_MM2 = 15000  # laptops and tablets; small devices have no spare floor to fill


@gate("integration.battery_fill", "integration",
      "In a laptop- or tablet-sized product the battery fills the free space at its height")
def battery_fill_gate(ctx: Context, res: GateResult) -> None:
    """Owner, laptop i11: most of the otherwise empty space should be battery, as in the reference. Fill = battery
    area / (battery + free area) at the battery's height, seen along its thinnest axis."""
    spec = ctx.spec()
    parts = _scene(ctx, res, require_pcba=True)
    r = mech.battery_fill(spec, parts)
    if r is None:
        raise NotApplicable("no battery in the spec")
    res.metrics.update(r)
    if r["cavity_mm2"] < BATTERY_FILL_MIN_CAVITY_MM2:
        res.info(f"cavity {r['cavity_mm2']} mm2: too small for the fill rule")
        return
    if r["fill"] < BATTERY_MIN_FILL:
        w, h = r["largest_free_mm"]
        res.error(f"the battery fills {100 * r['fill']:.0f}% of the free space at its height ({r['battery_mm2']} of "
                  f"{r['battery_mm2'] + r['free_mm2']} mm2); the largest empty area is {w} x {h} mm", "battery",
                  "use bigger or more identical Li-ion/Li-Po cells, joined into one pack with one protection board, to "
                  f"fill the free floor: at least {100 * BATTERY_MIN_FILL:.0f}%, as in the reference")


def view_rays(lens, rings: int = 2, grid: tuple[int, int] = (9, 7)) -> tuple[np.ndarray, np.ndarray]:
    """Rays of a camera's view cone: from points across the lens front, through the datasheet's horizontal and
    vertical field of view widened by its tolerance (corners included, so the diagonal is covered)."""
    ax = _unit(lens.axis)
    h = _unit(np.asarray(lens.h_axis, float) - np.dot(lens.h_axis, ax) * ax)
    v = np.cross(ax, h)
    th = np.tan(np.radians(lens.hfov_deg / 2 + lens.tol_deg))
    tv = np.tan(np.radians(lens.vfov_deg / 2 + lens.tol_deg))
    dirs = np.array([_unit(ax + a * th * h + b * tv * v)
                     for a in np.linspace(-1, 1, grid[0]) for b in np.linspace(-1, 1, grid[1])])
    c0 = np.asarray(lens.at_mm, float) + 0.05 * ax
    origins = [c0]
    r = lens.diameter_mm / 2 * 0.95
    for k in range(1, rings + 1) if r > 0 else ():
        for t in np.linspace(0, 2 * np.pi, 8, endpoint=False):
            origins.append(c0 + (r * k / rings) * (np.cos(t) * h + np.sin(t) * v))
    o = np.repeat(np.asarray(origins), len(dirs), axis=0)
    d = np.tile(dirs, (len(origins), 1))
    return o, d


@gate("integration.camera_view", "integration", "Every camera sees out: its whole field of view clears the case")
def camera_view_gate(ctx: Context, res: GateResult) -> None:
    spec = ctx.spec()
    cams = [pp for pp in spec.purchased if pp.lens is not None]
    if not cams:
        raise NotApplicable("no camera with a lens in the spec")
    parts = _scene(ctx, res, require_pcba=False)
    for pp in cams:
        o, d = view_rays(pp.lens)
        blockers = [(pid, p.mesh) for pid, p in parts.items()
                    if pid != pp.id and not (p.kind == "enclosure" and p.role == "window")]
        hits = []
        for pid, mesh in blockers:
            blocked = rays_any(mesh, o, d)
            if blocked.any():
                hits.append((pid, int(blocked.sum())))
        res.metrics[pp.id] = {"rays": len(o), "blocked": dict(hits),
                              "fov_deg": [pp.lens.hfov_deg, pp.lens.vfov_deg], "tol_deg": pp.lens.tol_deg}
        if hits:
            pid, n = max(hits, key=lambda t: t[1])
            res.error(f"{pp.id}: {n} of {len(o)} view rays ({pp.lens.hfov_deg} x {pp.lens.vfov_deg} deg + "
                      f"{pp.lens.tol_deg} deg) hit {pid}{' and others' if len(hits) > 1 else ''}: the case crops "
                      "the picture", pp.id,
                      "open the lens window into a cone (or a rectangle aligned with the image) that clears the field "
                      "of view from the lens front, or bring the lens up to the window")


@gate("integration.containment", "integration",
      "Nothing internal crosses the outer skin (only keys, windows, lenses and port parts show through)")
def containment_gate(ctx: Context, res: GateResult) -> None:
    """Owner, pocket-companion i1: dark triangles stood out of the case corners in every render. A PSA sheet with no
    model was its 66 x 74 mm dims box and stuck 2.2-2.7 mm out through the rounded corners of the front frame and
    rear shell; integration.assembly let it through because the shells were in its may_touch."""
    spec = ctx.spec()
    parts = _scene(ctx, res, require_pcba=True)
    if not any(p.kind == "enclosure" and p.role in mech.SKIN_ROLES for p in parts.values()):
        raise NotApplicable("no shell, door or window parts form an outer skin")
    exempt = mech.containment_exempt(spec)
    found = mech.containment(spec, parts, exempt)
    boards = [pid for pid in {f["part"] for f in found} if pid.startswith("pcba")]
    if boards:
        # A board may show its feature parts (a port's receptacle, an LED, a side key) through their openings.
        allowed: dict[str, list] = {}
        for pid in boards:
            bspec = spec.board if pid == "pcba" else next((b for b in spec.sub_boards if f"pcba:{b.id}" == pid), None)
            for pl in getattr(bspec, "placement", []) if bspec else []:
                if pl.feature:
                    m = mech.component_mesh(ctx.workspace, spec, pid, pl.ref, ctx.build)
                    if m is not None:
                        allowed.setdefault(pid, []).append(m)
        if allowed:
            found = mech.containment(spec, parts, exempt, allowed)
    res.metrics.update(checked=sum(1 for pid, p in parts.items() if pid not in exempt and not (
        p.kind == "enclosure" and p.role in mech.SKIN_ROLES + ("button", "strap"))), exempt=sorted(exempt & set(parts)),
        protrusions=found)
    for f in sorted(found, key=lambda f: -f["depth_mm"]):
        pp = next((q for q in spec.purchased if q.id == f["part"]), None)
        box = " (it has no `model`: it is its dims_mm box)" if pp is not None and not pp.model else ""
        res.error(f"{f['part']} sticks {f['depth_mm']} mm out through the outer skin at {f['at_mm']} "
                  f"({f['area_mm2']} mm2 of that slice is outside){box}", f["part"],
                  "give the part a `model` that follows the enclosure's corner radius, or shrink/move it inside the "
                  "skin; if it is meant to show (a key, a lens, a label), tie it to its feature or actuator, or set "
                  "`exposed: true` on the bought part")
    if not found:
        res.info(f"{res.metrics['checked']} internal parts stay inside the skin")
