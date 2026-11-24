"""System gates: a product built as several modules (see rea_hardware.system)."""

from __future__ import annotations

import numpy as np
import trimesh

from .. import system as S
from . import Context, GateResult, NotApplicable, Skip, gate


def _sys(ctx: Context):
    if not (ctx.workspace / S.SYSTEM_PATH).exists():
        raise NotApplicable("not a multi-module system (no rea/system.yaml)")
    if "system" not in ctx.cache:
        ctx.cache["system"] = S.validate_system(ctx.workspace)
    return ctx.cache["system"]


@gate("system.valid", "system", "System spec: modules, interfaces, power tree, assembly order are consistent")
def system_valid(ctx: Context, res: GateResult) -> None:
    sys_, problems = _sys(ctx)
    for p in problems:
        res.error(p, "rea/system.yaml")
    if sys_ is None:
        return
    res.metrics.update(modules=len(sys_.modules), build_modules=sum(m.kind == "build" for m in sys_.modules),
                       rails=len(sys_.power.rails), requirements=len(sys_.requirements))
    if not sys_.requirements:
        res.error("system requirements are empty: list every explicit ask in the prompt")


@gate("system.modules", "system", "Every built module passes all of its own gates")
def system_modules(ctx: Context, res: GateResult) -> None:
    sys_, _ = _sys(ctx)
    if sys_ is None:
        raise Skip("system spec invalid")
    results = S.module_results(ctx.workspace, sys_)
    res.metrics["modules"] = results
    for mid, r in results.items():
        if r["kind"] != "build":
            continue
        if r["verdict"] != "PASS":
            # v166: name the checks that did not run, so an INCOMPLETE module says why (issue spd2wfncqstb: three
            # not-applicable gates were SKIPs, fixed in v165; a SKIP now means a check that could not run yet)
            skipped = r.get("skipped") or []
            why = f"; not run: {', '.join(skipped[:8])}" if r["verdict"] == "INCOMPLETE" and skipped else ""
            res.error(f"module {mid}: verdict {r['verdict']} {r.get('counts', '')}{why}", f"modules/{mid}",
                      f"run `rea-hw gates modules/{mid}` and make the listed checks run and pass" if why else "")


@gate("system.assembly", "system", "Modules do not collide with each other, seated or along system insertion paths")
def system_assembly(ctx: Context, res: GateResult) -> None:
    sys_, _ = _sys(ctx)
    if sys_ is None:
        raise Skip("system spec invalid")
    meshes = {}
    for m in sys_.modules:
        mesh = S.module_mesh(ctx.workspace, m, sys_)
        if mesh is None:
            res.warn(f"module {m.id}: no geometry yet")
            continue
        meshes[m.id] = mesh
    if len(meshes) < 2:
        raise Skip("fewer than two modules with geometry")
    mgr = {k: trimesh.collision.CollisionManager() for k in meshes}
    for k, v in meshes.items():
        mgr[k].add_object(k, v)
    ids = list(meshes)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if mgr[a].in_collision_other(mgr[b]):
                res.error(f"modules {a} and {b} intersect when placed", fix="adjust world_position_mm in rea/system.yaml")
    installed = trimesh.collision.CollisionManager()
    have = False
    for step in sys_.assembly:
        mesh = meshes.get(step.module)
        if mesh is None:
            continue
        d = np.asarray(step.direction, float)
        d = d / (np.linalg.norm(d) or 1)
        if have and step.travel_mm > 0:
            n = max(2, int(step.travel_mm / 2.0))
            for k in range(n, 0, -1):
                tf = np.eye(4)
                tf[:3, 3] = -d * step.travel_mm * k / n
                hit, names = installed.in_collision_single(mesh, transform=tf, return_names=True)
                if hit:
                    res.error(f"module {step.module} hits {sorted(names)} on its way in "
                              f"({step.travel_mm * k / n:.0f} mm before seating)")
                    break
        installed.add_object(step.module, mesh)
        have = True
    res.metrics["modules_with_geometry"] = len(meshes)


@gate("system.cables", "system", "Every inter-module cable plugs into a real port on each module and is long enough")
def system_cables(ctx: Context, res: GateResult) -> None:
    sys_, _ = _sys(ctx)
    if sys_ is None:
        raise Skip("system spec invalid")
    if sys_.frame != "desk":
        raise NotApplicable("legacy system frame (no desk placement, no cable geometry)")
    cache: dict = {}
    for c in sys_.cables:
        try:
            a, na = S.cable_end(ctx.workspace, sys_, c.a, cache)
            b, nb = S.cable_end(ctx.workspace, sys_, c.b, cache)
        except LookupError as exc:
            res.error(f"cable {c.id}: {exc}", c.id, "use the id of a port feature in that module's spec")
            continue
        route = S.route_for(ctx.workspace, sys_, c, cache)
        need = float(np.sum(np.linalg.norm(np.diff(route, axis=0), axis=1)))
        # Nothing on the desk path may pass through a module (the first/last 25 mm are at the plugs).
        from .. import mech

        pts = mech.resample(route, 3.0)
        dist = np.minimum(np.linalg.norm(pts - a, axis=1), np.linalg.norm(pts - b, axis=1))
        pts = pts[dist > 25]
        for m in sys_.modules:
            mesh = S.module_mesh(ctx.workspace, m, sys_)
            if mesh is None or not len(pts):
                continue
            if mesh.is_watertight and mesh.contains(pts).any():
                res.error(f"cable {c.id}: its desk route passes through module {m.id}", c.id,
                          "move the modules, or the ports, so a cable can run around them")
                break
        res.metrics[c.id] = {"route_mm": round(need), "length_mm": c.length_mm}
        if c.length_mm < need:
            res.error(f"cable {c.id} ({c.kind}): {c.length_mm:.0f} mm is shorter than the desk route ({need:.0f} mm)",
                      c.id, "use a longer cable or move the modules closer")


@gate("system.film", "system", "System film: the camera never inside a module")
def system_film(ctx: Context, res: GateResult) -> None:
    """Desktop i18's system segment framed the power supply from inside the computer (owner review, 8 Nov)."""
    from .. import film

    _sys(ctx)
    if not (ctx.workspace / film.SYSTEM_FILM_LOG).exists():
        raise Skip("system film not rendered yet")
    rep = film.check_system(ctx.workspace)
    for e in rep["errors"]:
        res.error(e)
