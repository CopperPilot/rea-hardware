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
            res.error(f"module {mid}: verdict {r['verdict']} {r.get('counts', '')}", f"modules/{mid}")


@gate("system.assembly", "system", "Modules do not collide with each other, seated or along system insertion paths")
def system_assembly(ctx: Context, res: GateResult) -> None:
    sys_, _ = _sys(ctx)
    if sys_ is None:
        raise Skip("system spec invalid")
    meshes = {}
    for m in sys_.modules:
        mesh = S.module_mesh(ctx.workspace, m)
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
